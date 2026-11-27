# -*- coding: utf-8 -*-
"""清理 2026-11-21 Copilot 端到端测试在库里留下的 10 个调查批次（SUR202611210004~013）。

默认 **dry-run**：只统计 + 备份，不删任何行；加 `--apply` 才真正执行。

清理对象：
  * survey_batches 中 batch_no 形如 'SUR20261121%' 的测试批次（今日代测产物）；
  * 所有 survey_* 子表中 batch_id 指向这些批次的行（动态发现，含 base/result/台账）。

安全措施：
  * --apply 时先把全部待删行导出到 runtime/.state/test_batches_backup_<ts>.json；
  * 先删子表再删批次行，单事务提交，失败整体回滚；
  * 子表删除限定 tenant_code，防跨租户误伤。

跑法：
  runtime/windows/python/python.exe scripts/cleanup_test_batches.py            # 预览
  runtime/windows/python/python.exe scripts/cleanup_test_batches.py --apply    # 执行
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKUP_DIR = ROOT / "runtime" / ".state"

# 数据库连接参数来自 runtime/.state/runtime.env（与运行中后端同源，密码随机生成勿硬编码）
_env: dict[str, str] = {}
_runtime_env = BACKUP_DIR / "runtime.env"
if _runtime_env.exists():
    for line in _runtime_env.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            _env[key.strip()] = value.strip()

os.environ.update({
    "DATABASE_HOST": _env.get("DATABASE_HOST", "127.0.0.1"),
    "DATABASE_PORT": _env.get("DATABASE_PORT", "15432"),
    "DATABASE_NAME": _env.get("DATABASE_NAME", "erlunyanbao"),
    "DATABASE_USER": _env.get("DATABASE_USER", "RurallandContractExtension"),
    "DATABASE_PASSWORD": _env.get("DATABASE_PASSWORD", ""),
    "SECRET_KEY": "cleanup-only",
})
sys.path.insert(0, str(ROOT / "backend"))
os.chdir(ROOT / "backend")

import psycopg  # noqa: E402
from psycopg.rows import dict_row  # noqa: E402

from app.core.config import settings  # noqa: E402

DSN = (
    f"host={settings.database_host} port={settings.database_port} "
    f"dbname={settings.database_name} user={settings.database_user} "
    f"password={settings.database_password}"
)

# 动态发现所有带 batch_id 的 survey_* 子表（排除批次表本身）
CHILD_TABLES_SQL = """
    SELECT c.relname AS table_name
    FROM pg_attribute a
    JOIN pg_class c ON a.attrelid = c.oid
    JOIN pg_namespace n ON c.relnamespace = n.oid
    WHERE n.nspname = 'public'
      AND c.relkind = 'r'
      AND c.relname LIKE 'survey_%'
      AND c.relname <> 'survey_batches'
      AND a.attname = 'batch_id'
      AND NOT a.attisdropped
    ORDER BY c.relname
"""


def _json_default(value):
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, bytes):
        return {"__bytes__": value.hex()}
    return {"__repr__": repr(value)}


def main() -> None:
    apply = "--apply" in sys.argv

    with psycopg.connect(DSN, autocommit=True, row_factory=dict_row) as conn:
        cur = conn.cursor()

        batches = cur.execute(
            "SELECT id, batch_no, batch_name, region_name, status, tenant_code "
            "FROM survey_batches WHERE batch_no LIKE 'SUR20261121%' ORDER BY id"
        ).fetchall()
        print("=" * 72)
        print(f"测试批次清理 —— {'APPLY（会真正删除）' if apply else 'DRY-RUN（只预览）'}")
        print("=" * 72)
        if not batches:
            print("没有匹配的测试批次（batch_no LIKE 'SUR20261121%'），无事可做。")
            return
        batch_ids = [b["id"] for b in batches]
        tenants = sorted({b["tenant_code"] for b in batches})
        for b in batches:
            print(f"  id={b['id']}  {b['batch_no']}  {b['batch_name']}  ({b['region_name']}, {b['status']})")

        child_tables = [r["table_name"] for r in cur.execute(CHILD_TABLES_SQL).fetchall()]
        print(f"\n  涉及子表（{len(child_tables)} 张）: {', '.join(child_tables)}")

        # ── 统计 + 收集待删行 ──
        backup_payload: dict = {
            "created_at": datetime.now().strftime("%Y%m%d-%H%M%S"),
            "database": settings.database_name,
            "batches": batches,
        }
        total = 0
        table_rows: dict[str, list] = {}
        for table in child_tables:
            rows = cur.execute(
                f"SELECT * FROM {table} WHERE batch_id = ANY(%s) AND tenant_code = ANY(%s)",
                (batch_ids, tenants),
            ).fetchall()
            table_rows[table] = rows
            backup_payload[table] = rows
            total += len(rows)
            print(f"  {table:<42} {len(rows):>6} 行")
        print(f"\n  子表合计: {total} 行；批次行: {len(batches)} 行")

        # ── 备份 ──
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_path = BACKUP_DIR / f"test_batches_backup_{stamp}.json"
        backup_path.write_text(json.dumps(backup_payload, ensure_ascii=False, indent=2, default=_json_default), encoding="utf-8")
        print(f"  已备份全部待删行 -> {backup_path}")

        if not apply:
            print("\nDRY-RUN 结束，未做任何写入。确认无误后加 --apply 执行。")
            return

        # ── 执行：先子表后批次表，单事务 ──
        with conn.transaction():
            deleted: dict[str, int] = {}
            for table in child_tables:
                n = cur.execute(
                    f"DELETE FROM {table} WHERE batch_id = ANY(%s) AND tenant_code = ANY(%s) RETURNING id",
                    (batch_ids, tenants),
                ).fetchall()
                deleted[table] = len(n)
            removed_batches = cur.execute(
                "DELETE FROM survey_batches WHERE id = ANY(%s) RETURNING id",
                (batch_ids,),
            ).fetchall()

        print("\n已删除：")
        for table, n in deleted.items():
            if n:
                print(f"  {table:<42} {n:>6} 行")
        print(f"  survey_batches                              {len(removed_batches):>6} 行")

        # ── 复核 ──
        left_children = sum(
            len(cur.execute(
                f"SELECT 1 FROM {t} WHERE batch_id = ANY(%s) AND tenant_code = ANY(%s)",
                (batch_ids, tenants),
            ).fetchall())
            for t in child_tables
        )
        left_batches = len(cur.execute(
            "SELECT 1 FROM survey_batches WHERE id = ANY(%s)", (batch_ids,)
        ).fetchall())
        print(f"\n清理后残留复核: 子表 {left_children} 行, 批次 {left_batches} 行")
        print("全部为 0 即清理干净。" if not (left_children or left_batches) else "⚠ 仍有残留，请检查。")


if __name__ == "__main__":
    main()
