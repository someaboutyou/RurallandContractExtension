"""验证：共有人标记对齐 NY/T 2539-2016 C.19 是否代码表（1=是，2=否）。

背景：调查录入面板旧版把「共有人=否」硬编码写为 '0'，不在国标 C.19 值域
（1=是，2=否）内。本次改造：
  - migrations._normalize_sfgyr_yes_no_code：存量 '0' → '2'（幂等）；
  - data_import/row_import._normalize_yes_no：导入兜底归一；
  - excel_transfer：Excel 互导的否值解析从 '0' 切到 '2'（兼容旧表包 '0'）。

做六件事（全程独立临时库，不碰开发库 erlunyanbao）：
  A. 字典预设 nyt2539_c19_yes_no = {1:是, 2:否}；
  B. 造含 sfgyr='0'/'1'/'2'/NULL 的成员行（base+result）；
  C. 跑存量迁移后 '0' 全部变 '2'，其余值不动；
  D. 再跑一遍迁移（幂等），结果不变；
  E. row_import._normalize_yes_no 单元口径；
  F. excel_transfer._normalize_household 对「是/否/0/2」的解析。

跑法（必须用带依赖的那个解释器）：
  runtime/windows/python/python.exe scripts/_verify_sfgyr_c19.py
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / "runtime" / ".state" / "runtime.env"
TEST_DB = "erlunyanbao_sfgyrverify"
RESULT_PATH = ROOT / "runtime" / ".state" / "_verify_sfgyr_result.json"


def load_env() -> dict[str, str]:
    data: dict[str, str] = {}
    # 源码/配置文件带 BOM，必须用 utf-8-sig
    for line in ENV_PATH.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = value.strip()
    return data


env = load_env()
HOST = env["DATABASE_HOST"]
PORT = int(env["DATABASE_PORT"])
DB_USER = env["DATABASE_USER"]
DB_PWD = env["DATABASE_PASSWORD"]

import psycopg  # noqa: E402

# ---- 1. 重建临时库 ---------------------------------------------------------
with psycopg.connect(
    f"host={HOST} port={PORT} user={DB_USER} password={DB_PWD} dbname=postgres",
    autocommit=True,
) as conn:
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (TEST_DB,))
        if cur.fetchone():
            cur.execute(f'DROP DATABASE "{TEST_DB}" WITH (FORCE)')
        cur.execute(f'CREATE DATABASE "{TEST_DB}"')

# ---- 2. 让 app 连到临时库（必须在 import app 之前注入） --------------------
os.environ["DATABASE_HOST"] = HOST
os.environ["DATABASE_PORT"] = str(PORT)
os.environ["DATABASE_USER"] = DB_USER
os.environ["DATABASE_PASSWORD"] = DB_PWD
os.environ["DATABASE_NAME"] = TEST_DB
os.environ.setdefault("REGION_SEED_COUNTIES", "150526")

sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import func, select  # noqa: E402

from app.db.bootstrap import bootstrap_database  # noqa: E402
from app.db.migrations import _normalize_sfgyr_yes_no_code  # noqa: E402
from app.db.session import SessionLocal, engine  # noqa: E402
from app.models.dictionary import DictionaryItem  # noqa: E402
from app.models.survey import SurveyCbfJtcyBase, SurveyCbfJtcyResult  # noqa: E402
from app.services.data_import.row_import import _normalize_yes_no  # noqa: E402
from app.services.survey.excel_transfer import (  # noqa: E402
    NO,
    YES,
    SurveyServiceExcelTransferMixin,
)

checks: list[dict] = []
notes: list[str] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    checks.append({"name": name, "ok": bool(ok), "detail": str(detail)})
    print(("PASS " if ok else "FAIL ") + name + (f"  | {detail}" if detail else ""))


def write_result(code: int) -> None:
    RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULT_PATH.write_text(
        json.dumps({"exit": code, "checks": checks, "notes": notes}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


# ---- 3. 空库 bootstrap（含 upgrade_schema + seed） -------------------------
bootstrap_database()

# ---- A. 字典预设 ------------------------------------------------------------
with SessionLocal() as db:
    items = db.scalars(
        select(DictionaryItem).where(DictionaryItem.dict_type == "nyt2539_c19_yes_no").order_by(DictionaryItem.sort_order)
    ).all()
    mapping = {i.item_value: i.item_name for i in items}
check(
    "A. 字典 nyt2539_c19_yes_no = {1:是, 2:否}",
    mapping == {"1": "是", "2": "否"},
    f"实际: {mapping}",
)

# ---- B. 造成员行（sfgyr 覆盖 '0'/'1'/'2'/NULL） -----------------------------
NOW = datetime.now()
with SessionLocal() as db:
    for i, value in enumerate(["0", "1", "2", None]):
        uid = f"sfgyr-verify-{i}"
        db.add(
            SurveyCbfJtcyBase(
                tenant_code="t_verify",
                region_code="150526000000",
                batch_id=0,
                contractor_uid=f"c-{i}",
                member_uid=uid,
                base_contractor_code="150526000001000001",
                base_member_id_no=f"1505261990010{i}0000X",
                cbfbm="150526000001000001",
                cyxm=f"成员{i}",
                cyzjlx="1",
                cyzjhm=f"1505261990010{i}0000X",
                cyxb="1",
                yhzgx="09",
                sfgyr=value,
                initialized_from_table="verify",
                initialized_from_key=uid,
                initialized_at=NOW,
                snapshot_at=NOW,
            )
        )
        db.add(
            SurveyCbfJtcyResult(
                tenant_code="t_verify",
                region_code="150526000000",
                contractor_uid=f"c-{i}",
                member_uid=uid,
                cbfbm="150526000001000001",
                cyxm=f"成员{i}",
                cyzjlx="1",
                cyzjhm=f"1505261990010{i}0000X",
                cyxb="1",
                yhzgx="09",
                sfgyr=value,
                initialized_at=NOW,
            )
        )
    db.commit()


def collect_sfgyr() -> dict[str, list]:
    """按表返回 sfgyr 值 → 行数（键为 repr 便于区分 NULL 与空串）。"""
    out: dict[str, list] = {}
    with engine.connect() as conn:
        for table in ("survey_cbf_jtcy_base", "survey_cbf_jtcy_result"):
            rows = conn.exec_driver_sql(f"SELECT COALESCE(sfgyr, '(null)'), COUNT(*) FROM {table} GROUP BY 1").fetchall()
            out[table] = {r[0]: r[1] for r in rows}
    return out


# ---- C. 存量迁移：'0' → '2'，其余不动 ---------------------------------------
_normalize_sfgyr_yes_no_code(engine)
after = collect_sfgyr()
check(
    "C. 迁移后两表 sfgyr 无 '0'，'2' 各 2 行",
    all("0" not in t and t.get("2") == 2 for t in after.values()),
    f"实际: {after}",
)
check(
    "C2. 迁移保留 '1'（各 1 行）与 NULL（各 1 行）",
    all(t.get("1") == 1 and t.get("(null)") == 1 for t in after.values()),
    "",
)

# ---- D. 幂等：再跑一遍结果不变 ----------------------------------------------
_normalize_sfgyr_yes_no_code(engine)
again = collect_sfgyr()
check("D. 二次迁移幂等", again == after, f"二次: {again}")

# ---- E. 导入兜底 _normalize_yes_no -------------------------------------------
cases = {"0": "2", "1": "1", "2": "2", None: None, "": ""}
bad = {repr(k): (v, _normalize_yes_no(k)) for k, v in cases.items() if _normalize_yes_no(k) != v}
check("E. row_import._normalize_yes_no 口径（0→2，其余透传）", not bad, f"不符: {bad}")

# ---- F. excel_transfer 解析（是→1；否/0/2→2；其他→空） ----------------------
mixin = object.__new__(SurveyServiceExcelTransferMixin)
with SessionLocal() as db:
    block = {
        "cbfbm": "150526000001000001",
        "members": [
            {"name": "甲", "is_co_owner_raw": YES},
            {"name": "乙", "is_co_owner_raw": NO},
            {"name": "丙", "is_co_owner_raw": "0"},
            {"name": "丁", "is_co_owner_raw": "2"},
            {"name": "戊", "is_co_owner_raw": ""},
        ],
    }
    data, errors = mixin._normalize_household(block, db)
    got = {m["name"]: m["is_co_owner"] for m in (data or {}).get("members", [])}
expected = {"甲": "1", "乙": "2", "丙": "2", "丁": "2", "戊": ""}
check("F. excel_transfer 共有人解析（旧 '0' 兼容归一为 '2'）", got == expected, f"实际: {got}；errors={errors}")

# ---- 结果 -------------------------------------------------------------------
failed = [c for c in checks if not c["ok"]]
print(f"\n共 {len(checks)} 项，通过 {len(checks) - len(failed)} 项，失败 {len(failed)} 项")
if failed:
    write_result(1)
    sys.exit(1)
write_result(0)
print(f"结果已写入 {RESULT_PATH}")
