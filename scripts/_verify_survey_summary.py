"""离线联调：验证「承包方管理列表：已调查/未调查状态列 + 只看未调查开关」三件事（服务层）。

跑法（必须用带依赖的那个解释器）：
  runtime/windows/python/python.exe scripts/_verify_survey_summary.py

只读脚本，不写任何数据。验证点：
  1. surveySummary 的 notStarted / surveyed 计数与直接 SQL 按 task_status 分组统计一致；
  2. surveyProgress=not_started 时返回行的 taskStatus 全为 not_started；
  3. surveyProgress=surveyed 时返回行的 taskStatus 全部落在 surveyed_task_statuses
     （surveyed/changed/unchanged/confirmed）；
  4. 口径自检：dashboard_repository.SURVEYED_TASK_STATUSES 与
     SurveyServiceBase.surveyed_task_statuses 同源（集合相等）。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULT_PATH = ROOT / "runtime" / ".state" / "_verify_survey_summary.txt"


def load_env() -> dict[str, str]:
    data: dict[str, str] = {}
    # 配置文件带 BOM，必须用 utf-8-sig
    for line in (ROOT / "runtime" / ".state" / "runtime.env").read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = value.strip()
    return data


for _key, _value in load_env().items():
    os.environ.setdefault(_key, _value)
os.environ.setdefault("SECRET_KEY", "verify-only")

sys.path.insert(0, str(ROOT / "backend"))
os.chdir(ROOT / "backend")

import importlib  # noqa: E402

from sqlalchemy import func, select  # noqa: E402

from app.db.session import SessionLocal, set_current_user  # noqa: E402
from app.models.survey import SurveyBatch, SurveyCbfBase  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services.survey_service import survey_service  # noqa: E402

OUT: list[str] = []


def log(*parts) -> None:
    OUT.append(" ".join(str(part) for part in parts))


def dump_row(row: dict) -> str:
    return (
        f"id={row['id']} cbfbm={row['cbfbm']} cbfmc={row['cbfmc']} "
        f"taskStatus={row.get('taskStatus')}"
    )


def main() -> None:
    # 口径自检：repository 与 service 的「已调查」集合必须同源相等。
    dashboard_repository = importlib.import_module("app.repositories.dashboard_repository")
    repo_set = set(dashboard_repository.SURVEYED_TASK_STATUSES)
    svc_set = set(survey_service.surveyed_task_statuses)
    log("=== 0. 口径自检（已调查集合同源）===")
    log("   dashboard_repository.SURVEYED_TASK_STATUSES =", sorted(repo_set))
    log("   SurveyServiceBase.surveyed_task_statuses    =", sorted(svc_set))
    assert repo_set == svc_set, f"口径漂移！repository={sorted(repo_set)} service={sorted(svc_set)}"
    log("   OK：两处集合相等")

    db = SessionLocal()
    try:
        admin = db.get(User, 1)
        assert admin is not None, "找不到 admin 用户（id=1）"
        set_current_user(db, admin)
        log(f"   admin: id={admin.id} username={admin.username} role.data_scope={admin.role.data_scope}")

        # 找混合状态、承包方数据最多的批次做验证（全 not_started 的批次验不出
        # surveyed 分支；这里优先取有已调查数据的批次）。
        batch_row = db.execute(
            select(SurveyCbfBase.batch_id, func.count(SurveyCbfBase.id).label("cnt"))
            .where(SurveyCbfBase.task_status != "not_started")
            .group_by(SurveyCbfBase.batch_id)
            .order_by(func.count(SurveyCbfBase.id).desc())
            .limit(1)
        ).first()
        if batch_row is None:
            raise RuntimeError("survey_cbf_base 表没有任何已调查数据，无法验证 surveyed 分支")
        batch_id = int(batch_row[0])

        batch = db.get(SurveyBatch, batch_id)
        log(f"   验证批次: id={batch_id} name={batch.batch_name} tenant={batch.tenant_code} status={batch.status}")

        # 直接 SQL 的 task_status 分组统计（不加任何权限过滤，底数）。
        raw = db.execute(
            select(SurveyCbfBase.task_status, func.count(SurveyCbfBase.id))
            .where(SurveyCbfBase.batch_id == batch_id)
            .group_by(SurveyCbfBase.task_status)
        ).all()
        raw_map = {status: int(count or 0) for status, count in raw}
        log("   直接 SQL 分组统计（底数）:", raw_map)

        surveyed = survey_service.surveyed_task_statuses
        expected_not_started = raw_map.get("not_started", 0)
        expected_surveyed = sum(count for status, count in raw_map.items() if status in surveyed)
        log(f"   期望 summary: notStarted={expected_not_started} surveyed={expected_surveyed}")

        # ---- 1. 默认查询：检查 surveySummary 与 SQL 统计一致 ----
        log("=== 1. 默认查询（surveyProgress=None）===")
        default = survey_service.list_tasks(db, batch_id, 1, 10, None, None, None, admin)
        summary = default.get("surveySummary")
        log("   返回 keys =", sorted(default.keys()))
        log("   surveySummary =", summary)
        assert summary is not None, "默认查询未返回 surveySummary"
        assert summary["notStarted"] == expected_not_started, (
            f"notStarted 不一致：summary={summary['notStarted']} sql={expected_not_started}"
        )
        assert summary["surveyed"] == expected_surveyed, (
            f"surveyed 不一致：summary={summary['surveyed']} sql={expected_surveyed}"
        )
        log("   OK：surveySummary 与 SQL 统计一致")
        log("   默认列表前几行：")
        for row in default["items"][:5]:
            log("     ", dump_row(row))

        # ---- 2. 只看未调查 ----
        log("=== 2. surveyProgress=not_started ===")
        unsurveyed = survey_service.list_tasks(
            db, batch_id, 1, 50, None, None, None, admin, survey_progress="not_started"
        )
        log("   total =", unsurveyed["total"])
        bad = [row for row in unsurveyed["items"] if row.get("taskStatus") != "not_started"]
        assert not bad, f"not_started 过滤泄漏了非未调查行：{[dump_row(r) for r in bad]}"
        log("   OK：所有行 taskStatus 均为 not_started")
        assert unsurveyed["total"] == expected_not_started, (
            f"not_started 总数不一致：total={unsurveyed['total']} sql={expected_not_started}"
        )
        log(f"   OK：total={unsurveyed['total']} 与 SQL 的 not_started 计数一致")
        # summary 应仍是批次底数，不受开关影响（⛔ 关键回归点：曾被状态条件污染）
        assert unsurveyed["surveySummary"] == {"notStarted": expected_not_started, "surveyed": expected_surveyed}, (
            f"开关开启后 summary 被污染：{unsurveyed['surveySummary']}"
        )
        log("   OK：开关开启时 surveySummary 仍为批次底数（未被状态过滤污染）")

        # ---- 3. 只看已调查 ----
        log("=== 3. surveyProgress=surveyed ===")
        surveyed_res = survey_service.list_tasks(
            db, batch_id, 1, 50, None, None, None, admin, survey_progress="surveyed"
        )
        log("   total =", surveyed_res["total"])
        bad2 = [
            row for row in surveyed_res["items"] if row.get("taskStatus") not in surveyed
        ]
        assert not bad2, f"surveyed 过滤泄漏了非已调查行：{[dump_row(r) for r in bad2]}"
        log("   OK：所有行 taskStatus 均在 surveyed_task_statuses 内")
        assert surveyed_res["total"] == expected_surveyed, (
            f"surveyed 总数不一致：total={surveyed_res['total']} sql={expected_surveyed}"
        )
        log(f"   OK：total={surveyed_res['total']} 与 SQL 的已调查计数一致")
        # summary 同样必须是批次底数
        assert surveyed_res["surveySummary"] == {"notStarted": expected_not_started, "surveyed": expected_surveyed}, (
            f"surveyed 开关下 summary 被污染：{surveyed_res['surveySummary']}"
        )
        log("   OK：surveyed 开关下 surveySummary 仍为批次底数")

        # ---- 4. 边界：task_status 精确过滤仍可用 ----
        log("=== 4. 边界：task_status 精确过滤（confirmed）===")
        confirmed_res = survey_service.list_tasks(
            db, batch_id, 1, 5, None, "confirmed", None, admin
        )
        log("   total =", confirmed_res["total"])
        bad3 = [row for row in confirmed_res["items"] if row.get("taskStatus") != "confirmed"]
        assert not bad3, f"task_status=confirmed 过滤泄漏：{[dump_row(r) for r in bad3]}"
        log("   OK：task_status 精确过滤正常（优先于 surveyProgress 分支）")

        log("=== 全部通过 ===")
    finally:
        db.close()


if __name__ == "__main__":
    try:
        main()
    finally:
        RESULT_PATH.write_text("\n".join(OUT) + "\n", encoding="utf-8")
        print("\n".join(OUT))