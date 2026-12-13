# -*- coding: utf-8 -*-
"""探针脚本（只读）：查当前 license 授权码 + 业务表区域分布，为 E2E 验证挑样本。

用法: runtime\\windows\\python\\python.exe scripts\\_probe_license_scope.py
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

# ⛔ 离线脚本先注环境变量再 import app（默认端口 5432 是错的，真实 15432）
# 数据库随机密码在 runtime/.state/runtime.env（start-postgres.ps1 生成）
_runtime_env = ROOT / "runtime" / ".state" / "runtime.env"
if _runtime_env.exists():
    for _line in _runtime_env.read_text(encoding="utf-8-sig").splitlines():
        _line = _line.strip()
        if _line and not _line.startswith("#") and "=" in _line:
            _k, _v = _line.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip())
os.environ.setdefault("DATABASE_PORT", "15432")
os.environ.setdefault("JWT_SECRET_KEY", os.urandom(32).hex())

from app.core.config import settings  # noqa: E402
print("DB URI:", settings.sqlalchemy_database_uri.replace(
    settings.database_password, "***"))

from sqlalchemy import text  # noqa: E402
from app.db.session import engine  # noqa: E402

# 授权码（license 校验器直读，不走 DB 水位）
from app.core.license.license_validator import LicenseValidator  # noqa: E402
v = LicenseValidator(ROOT / "backend" / "storage" / "license.dat")
r = v.validate()
codes = v.get_authorized_region_codes()
print(f"license status={r.status.value} codes={codes}")

with engine.connect() as conn:
    # 找带 region_code 的业务表
    tables = [row[0] for row in conn.execute(text(
        "SELECT table_name FROM information_schema.columns "
        "WHERE column_name = 'region_code' AND table_schema = 'public' "
        "ORDER BY table_name"
    ))]
    print(f"\n带 region_code 的表（{len(tables)} 张）:")
    for t in tables:
        cnt = conn.execute(text(f'SELECT count(*) FROM "{t}"')).scalar()
        print(f"  {t}: {cnt} 行")

    # 对行数最多的前几张表看区域分布
    print("\n各表区域分布（前 15）:")
    for t in tables:
        cnt = conn.execute(text(f'SELECT count(*) FROM "{t}"')).scalar()
        if cnt == 0:
            continue
        rows = conn.execute(text(
            f'SELECT region_code, count(*) AS n FROM "{t}" '
            f'GROUP BY region_code ORDER BY n DESC LIMIT 15'
        )).all()
        print(f"\n  [{t}] (共 {cnt} 行)")
        for rc, n in rows:
            mark = "  <== 授权范围内" if rc and any(rc.startswith(c) for c in codes) else ""
            print(f"    {rc}: {n}{mark}")