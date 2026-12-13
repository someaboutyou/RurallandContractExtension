# -*- coding: utf-8 -*-
"""一次性修复部署机 users.tenant_code 外键违约导致后端无法启动的问题。

背景（2026-12-12 部署机实锤）：
    旧包启动迁移 _upgrade_users 会把所有 tenant_code IS NULL 的用户回填成
    LEFT(r.code, 6)；「所属区域」落在省/市级行（如 150000）的用户会产出
    tenants 表里不存在的码，撞 fk_users_tenant_code_tenants 外键，后端启动死。
    根因与代码侧修复见 app/db/migrations.py::_upgrade_users 的注释。

本脚本做的事（只动 users 两列 + 缺则补县级租户，不删任何数据）：
    1. 摸底打印：欠账用户 / 现有租户 / 县级区域。
    2. 补租户：regions 里的县级行若没有对应 tenants 行，缺则补（幂等）。
    3. 回填①：home 在县/镇/村级的用户，直接补对应县级租户码（不动 region_id）。
    4. 回填②：home 落在省/市级行的用户，所属区域归位到部署地县级区域 + 补租户码
       （与修复后代码口径一致；区域授权 user_region_permissions 一行不动）。
    5. 自检：模拟旧包回填 SQL，结果必须为 0 行才提交事务，否则整体回滚。

用法（目标机，用自带 runtime python）：
    runtime\\windows\\python\\python.exe scripts\\fix_users_tenant_code.py
    试跑不出库：runtime\\windows\\python\\python.exe scripts\\fix_users_tenant_code.py --dry-run
    数据库参数默认读 runtime\\.state\\runtime.env，可用 --db-* 覆盖（便于对临时库验证）。
"""
import argparse
import os
import sys
from pathlib import Path

import psycopg

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RUNTIME_ENV = PROJECT_ROOT / "runtime" / ".state" / "runtime.env"

DEFAULTS = {
    "DATABASE_HOST": "127.0.0.1",
    "DATABASE_PORT": "15432",
    "DATABASE_NAME": "erlunyanbao",
    "DATABASE_USER": "RurallandContractExtension",
    "DATABASE_PASSWORD": "",
}

# 摸底：欠账用户（tenant_code IS NULL）。region_id 为空的不危险（旧回填 JOIN 不中）。
SQL_PENDING = """
SELECT u.id, u.username, COALESCE(r.code, ''), COALESCE(r.level, '')
FROM users u LEFT JOIN regions r ON r.id = u.region_id
WHERE u.tenant_code IS NULL
ORDER BY u.id
"""

SQL_LIST_TENANTS = "SELECT code, name FROM tenants ORDER BY code"
SQL_LIST_COUNTIES = "SELECT code, name FROM regions WHERE level = 'county' ORDER BY code"

# 缺则补县级租户（幂等；tenants.region_code 有唯一约束，code 是主键）
SQL_ENSURE_COUNTY_TENANTS = """
INSERT INTO tenants (code, name, region_code, status)
SELECT LEFT(r.code, 6), r.name, r.code, 'active'
FROM regions r
WHERE r.level = 'county'
ON CONFLICT (code) DO NOTHING
"""

# 回填①：能对上县级租户的，只补 tenant_code，不动 region_id
SQL_BACKFILL_MATCHED = """
UPDATE users u
SET tenant_code = t.code
FROM regions r
JOIN tenants t ON t.code = LEFT(r.code, 6)
WHERE u.region_id = r.id AND u.tenant_code IS NULL
RETURNING u.username, t.code
"""

# 回填②：home 落在省/市级行（对不上租户）的，归位到部署地县级区域 + 补租户码
SQL_REHOME_TO_COUNTY = """
WITH county AS (
    SELECT r.id AS rid, t.code AS tcode
    FROM regions r
    JOIN tenants t ON t.code = LEFT(r.code, 6)
    WHERE r.level = 'county'
    ORDER BY r.code
    LIMIT 1
)
UPDATE users u
SET region_id = county.rid,
    tenant_code = county.tcode
FROM county
WHERE u.tenant_code IS NULL AND u.region_id IS NOT NULL
RETURNING u.username, county.tcode
"""

# 自检：模拟旧包 _upgrade_users 的回填，命中行数必须为 0
SQL_EMULATE_OLD_BACKFILL = """
SELECT u.username, LEFT(r.code, 6) AS would_set
FROM users u JOIN regions r ON r.id = u.region_id
WHERE u.tenant_code IS NULL
"""


def load_db_config(args) -> dict:
    config = dict(DEFAULTS)
    if RUNTIME_ENV.is_file():
        for line in RUNTIME_ENV.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            if key in config:
                config[key] = value.strip()
    for key in config:
        override = getattr(args, key.lower())
        if override:
            config[key] = override
    return config


def section(title: str) -> None:
    print(f"\n──── {title} ────")


def main() -> int:
    parser = argparse.ArgumentParser(description="修复 users.tenant_code 外键违约（2026-12-12 部署机止血）")
    parser.add_argument("--dry-run", action="store_true", help="只摸底和演示，不写库")
    for key in DEFAULTS:
        parser.add_argument(f"--{key.lower().replace('_', '-')}", dest=key.lower(), default=None,
                            help=f"覆盖 {key}（默认读 runtime.env）")
    args = parser.parse_args()

    config = load_db_config(args)
    conninfo = (
        f"host={config['DATABASE_HOST']} port={config['DATABASE_PORT']} "
        f"dbname={config['DATABASE_NAME']} user={config['DATABASE_USER']} "
        f"password={config['DATABASE_PASSWORD']}"
    )
    print(f"目标库：{config['DATABASE_HOST']}:{config['DATABASE_PORT']}/{config['DATABASE_NAME']}"
          f"{'  [DRY-RUN]' if args.dry_run else ''}")

    with psycopg.connect(conninfo) as conn:
        conn.execute("SET search_path TO public")
        cur = conn.cursor()

        section("1. 摸底：tenant_code 为空的用户")
        pending = cur.execute(SQL_PENDING).fetchall()
        dangerous = [row for row in pending if row[2]]  # region_id 已绑定，会被旧回填扫到
        harmless = [row for row in pending if not row[2]]  # 未绑定区域，旧回填 JOIN 不中
        if not pending:
            print("  无欠账用户，本脚本无事可做（可能已修复）。")
        for uid, username, region_code, level in pending:
            tag = "待修复" if region_code else "无需处理（未绑定区域）"
            print(f"  [{tag}] id={uid} {username}  region={region_code or '-'} ({level or '-'})")

        section("2. 摸底：现有租户 / 县级区域")
        tenants = cur.execute(SQL_LIST_TENANTS).fetchall()
        print("  tenants: " + (", ".join(f"{code}({name})" for code, name in tenants) or "（空）"))
        counties = cur.execute(SQL_LIST_COUNTIES).fetchall()
        print("  县级区域: " + (", ".join(f"{code}({name})" for code, name in counties) or "（空）"))

        section("3. 修复")
        if args.dry_run:
            print("  DRY-RUN：以下语句不会执行。")
            print("  - 缺则补县级租户；回填① 补 tenant_code；回填② 省市级 home 归位县级区域。")
            conn.rollback()
            return 0

        changed: list[tuple[str, str, str]] = []  # (username, 动作, 结果)

        # 缺则补县级租户（先补，回填才有可引用的租户行）
        cur.execute(SQL_ENSURE_COUNTY_TENANTS)
        tenants = cur.execute(SQL_LIST_TENANTS).fetchall()
        print(f"  补租户后 tenants: {', '.join(code for code, _ in tenants) or '（仍为空）'}")

        # 回填①
        rows = cur.execute(SQL_BACKFILL_MATCHED).fetchall()
        for username, tcode in rows:
            changed.append((username, "补租户码", tcode))
            print(f"  回填① {username}: tenant_code → {tcode}")

        # 回填②（①没覆盖到的：home 在省/市级行）
        rows = cur.execute(SQL_REHOME_TO_COUNTY).fetchall()
        for username, tcode in rows:
            changed.append((username, "归位县级区域+补租户码", tcode))
            print(f"  回填② {username}: region_id → 部署地县级区域, tenant_code → {tcode}")

        section("4. 自检：模拟旧包回填，命中必须为 0 行")
        leftover = cur.execute(SQL_EMULATE_OLD_BACKFILL).fetchall()
        if leftover:
            for username, would_set in leftover:
                print(f"  ✗ 仍会违约：{username} → {would_set}")
            conn.rollback()
            print("\n结果：自检未通过，已整体回滚，数据库未做任何修改。请把上面输出发给开发。")
            return 1
        print("  ✓ 旧包回填 SQL 命中 0 行，重启后端不会再撞外键。")

        conn.commit()
        section("5. 结果")
        print(f"  共修复 {len(changed)} 个用户：{'、'.join(u for u, _, _ in changed) or '0'}")
        if harmless:
            names = "、".join(u for _, u, _, _ in harmless)
            print(f"  另有 {len(harmless)} 个未绑定区域的用户无需处理：{names}")
        print("  现在可以通过启动器（或 start-all.ps1）正常启动系统了。")
        print("  ⚠ 旧包未修，新建『授权只勾省级』的用户仍会复发；请尽快换上修复后的新包。")
        return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except psycopg.OperationalError as exc:
        print(f"\n连接数据库失败：{exc}", file=sys.stderr)
        print("确认 PostgreSQL 已启动、runtime\\.state\\runtime.env 里的连接参数正确。", file=sys.stderr)
        sys.exit(2)
