"""全量比对：ORM 模型列 vs 数据库实际列，找出「模型有、库里没有」的漂移。

背景（2026-12-01）：ycbjyqzlsh 进了模型（nyt2539.Cbjyqzdjb）但库里没有，
导入一跑就 UndefinedColumn。create_all 只建缺表不补缺列，migrations.py 又没有
对应的补列迁移 —— 这类漂移必须能一次性扫出来。

只读，不改库。报告落 runtime/.state/_verify_model_db_sync.json。

跑法（必须用带依赖的解释器）：
  runtime/windows/python/python.exe scripts/_verify_model_db_sync.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / "runtime" / ".state" / "runtime.env"
RESULT_PATH = ROOT / "runtime" / ".state" / "_verify_model_db_sync.json"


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
os.environ.setdefault("DATABASE_PORT", "15432")
for key in ("DATABASE_HOST", "DATABASE_PORT", "DATABASE_USER", "DATABASE_PASSWORD", "DATABASE_NAME"):
    # 外部环境变量优先（本机可能有多套部署副本，runtime.env 的密码未必是当前在跑那套的）
    if env.get(key):
        os.environ.setdefault(key, env[key])

sys.path.insert(0, str(ROOT / "backend"))

# import app.main 确保所有模型模块都被注册（含 UserRegionPermission 等）
import app.main  # noqa: F401,E402
from sqlalchemy import inspect  # noqa: E402

from app.db.session import engine  # noqa: E402
from app.models.base import Base  # noqa: E402

inspector = inspect(engine)
db_tables = set(inspector.get_table_names())

missing_tables: list[str] = []
missing_columns: dict[str, list[dict]] = {}
extra_columns: dict[str, list[str]] = {}

for table in sorted(Base.metadata.tables):
    model_cols = Base.metadata.tables[table].columns
    if table not in db_tables:
        missing_tables.append(table)
        continue
    db_cols = {c["name"] for c in inspector.get_columns(table)}
    gone = [
        {"name": c.name, "type": str(c.type), "nullable": c.nullable}
        for c in model_cols
        if c.name not in db_cols
    ]
    if gone:
        missing_columns[table] = gone
    extra = sorted(db_cols - {c.name for c in model_cols})
    if extra:
        extra_columns[table] = extra

result = {
    "database": os.environ["DATABASE_NAME"],
    "model_tables": len(Base.metadata.tables),
    "missing_tables": sorted(missing_tables),
    "missing_columns": missing_columns,
    "extra_columns": extra_columns,
}
RESULT_PATH.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

print(f"库: {result['database']}  模型表数: {result['model_tables']}")
if missing_tables:
    print(f"\n[缺表] {len(missing_tables)} 张（create_all 能兜）:")
    for t in missing_tables:
        print(f"  - {t}")
if missing_columns:
    print(f"\n[缺列] {len(missing_columns)} 张表 —— ORM 一查就炸，必须补迁移:")
    for t, cols in missing_columns.items():
        for c in cols:
            print(f"  - {t}.{c['name']}  {c['type']}  nullable={c['nullable']}")
if extra_columns:
    print(f"\n[多列] {len(extra_columns)} 张表（库里有、模型没有，仅提示）:")
    for t, cols in extra_columns.items():
        print(f"  - {t}: {', '.join(cols)}")
if not (missing_tables or missing_columns):
    print("\n✅ 模型与库结构一致（无缺表/缺列）")
print(f"\n报告: {RESULT_PATH}")
sys.exit(1 if missing_columns else 0)
