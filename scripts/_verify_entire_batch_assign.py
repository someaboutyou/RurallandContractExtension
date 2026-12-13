"""验证 assign_tasks 的整批改派（entireBatch=True）。

夹具按「当前状态」动态挑批次：挑一个 active、任务数 1~200 的批次，
记录全部任务行的原归属 → 整批改派给另一名在职用户 → 逐行校验 →
按原值完整还原并提交。中途任何一步失败都会走 finally 还原。

前置：runtime/env 里数据库端口必须是真实值（15432）；
     脚本自身先注 os.environ 再 import app（铁律）。
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for line in (ROOT / "runtime" / ".state" / "runtime.env").read_text(encoding="utf-8-sig").splitlines():
    text = line.strip()
    if not text or text.startswith("#") or "=" not in text:
        continue
    key, value = text.split("=", 1)
    os.environ.setdefault(key.strip(), value.strip())

sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import func, select  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.models.survey import SurveyBatch, SurveyCbfBase  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services.survey import survey_service  # noqa: E402

FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    tag = "PASS" if cond else "FAIL"
    print(f"[{tag}] {name}" + (f"  {detail}" if detail else ""))
    if not cond:
        FAILS.append(name)


db = SessionLocal()
snapshot: list[dict] = []
batch_id: int | None = None
try:
    # ---- 挑夹具批次：active、户数适中、有归属人 ----
    rows = db.scalars(
        select(SurveyBatch).where(SurveyBatch.status == "active").order_by(SurveyBatch.id.desc())
    ).all()
    batch = None
    for item in rows:
        count = db.scalar(
            select(func.count(SurveyCbfBase.id))
            .where(SurveyCbfBase.batch_id == item.id)
            .execution_options(skip_tenant_scope=True)
        )
        has_owner = db.scalar(
            select(func.count(SurveyCbfBase.id))
            .where(SurveyCbfBase.batch_id == item.id, SurveyCbfBase.assigned_to.is_not(None))
            .execution_options(skip_tenant_scope=True)
        )
        if count and 1 <= count <= 200 and has_owner:
            batch = item
            break
    if batch is None:
        print("没有满足条件的 active 批次（1~200 户且有归属人），跳过验证")
        sys.exit(1)
    batch_id = batch.id
    tasks = db.scalars(
        select(SurveyCbfBase).where(SurveyCbfBase.batch_id == batch_id)
        .execution_options(skip_tenant_scope=True)
    ).all()
    snapshot = [
        {
            "uid": t.contractor_uid,
            "assigned_to": t.assigned_to,
            "assigned_to_name": t.assigned_to_name,
            "assigned_at": t.assigned_at,
        }
        for t in tasks
    ]
    print(f"夹具批次: id={batch_id} {batch.batch_name or batch.batch_no}  任务数={len(tasks)}")

    admin = db.scalar(select(User).where(User.username == "admin"))
    old_owner_ids = {s["assigned_to"] for s in snapshot if s["assigned_to"]}
    target = db.scalar(
        select(User).where(User.status == "active", User.id.not_in(old_owner_ids | {admin.id})).limit(1)
    )
    if target is None:
        print("找不到与现归属人不重合的在职用户，跳过验证")
        sys.exit(1)
    print(f"改派目标: {target.username} (id={target.id})")

    # ---- 1. 整批改派 ----
    result = survey_service.assign_tasks(
        db, batch_id, {"entireBatch": True, "contractorUids": [], "assigneeId": target.id}, admin
    )
    check("整批改派 updated=任务数", result["updated"] == len(tasks), f"updated={result['updated']}")
    check("整批改派 missing 为空", result["missing"] == [])

    db.expire_all()
    after = db.scalars(
        select(SurveyCbfBase).where(SurveyCbfBase.batch_id == batch_id)
        .execution_options(skip_tenant_scope=True)
    ).all()
    check("全部行归属=目标人", all(t.assigned_to == target.id for t in after))
    check("全部行归属名=目标人姓名", all(t.assigned_to_name == target.real_name for t in after))
    check("全部行分配时间已写", all(t.assigned_at is not None for t in after))

    # ---- 2. 整批收回分配 ----
    result2 = survey_service.assign_tasks(
        db, batch_id, {"entireBatch": True, "contractorUids": [], "assigneeId": None}, admin
    )
    check("整批收回 updated=任务数", result2["updated"] == len(tasks))
    db.expire_all()
    after2 = db.scalars(
        select(SurveyCbfBase).where(SurveyCbfBase.batch_id == batch_id)
        .execution_options(skip_tenant_scope=True)
    ).all()
    check("收回后全部行未分配", all(t.assigned_to is None for t in after2))

    # ---- 3. 空批次整批分配应 400 ----
    empty_result = None
    try:
        survey_service.assign_tasks(
            db, -999, {"entireBatch": True, "contractorUids": [], "assigneeId": target.id}, admin
        )
    except Exception as exc:  # noqa: BLE001
        empty_result = exc
    check("不存在批次被拒", empty_result is not None, type(empty_result).__name__)

finally:
    # ---- 还原原值 ----
    if snapshot and batch_id is not None:
        tasks_back = db.scalars(
            select(SurveyCbfBase).where(SurveyCbfBase.batch_id == batch_id)
            .execution_options(skip_tenant_scope=True)
        ).all()
        by_uid = {s["uid"]: s for s in snapshot}
        for t in tasks_back:
            old = by_uid.get(t.contractor_uid)
            if old is None:
                continue
            t.assigned_to = old["assigned_to"]
            t.assigned_to_name = old["assigned_to_name"]
            t.assigned_at = old["assigned_at"]
        db.commit()
        print(f"已还原批次 {batch_id} 的 {len(snapshot)} 行归属原值")
    db.close()

print()
if FAILS:
    print(f"验证未通过：{len(FAILS)} 项 -> {'、'.join(FAILS)}")
    sys.exit(1)
print("全部通过")
