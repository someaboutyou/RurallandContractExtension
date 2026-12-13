# -*- coding: utf-8 -*-
"""真库 E2E 验证：license 行政区限制是否真正生效（2026-12-08）。

当前 license = 150526（扎鲁特旗，县级）。库内业务数据全部在授权范围内，
因此：
  - 查询侧：全表查询只返回范围内行（天然验证，无范围外样本可漏出即通过）；
  - 写入侧：事务内注入范围外行 → before_flush 应 403；事务内注入范围内行
    → 应放行（验证钩子不误伤），全部回滚不落库。

⛔ 只读 + 回滚：本脚本不向真实库写入任何数据（事务结束即回滚）。
用法: runtime\\windows\\python\\python.exe scripts\\_verify_license_scope_live.py
"""
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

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
from app.core.license.license_validator import LicenseValidator  # noqa: E402
from app.core.license import clock_guard  # noqa: E402

# ⛔ 打桩时钟水位文件：不写真实 storage 的水位
clock_guard._WATERMARK_FILE = ROOT / "runtime" / ".state" / "license_scope_live_wm"

LICENSE_PATH = ROOT / "backend" / "storage" / "license.dat"
validator = LicenseValidator(LICENSE_PATH)
result = validator.validate()
authorized = validator.get_authorized_region_codes()

# 打桩：数据面统一走该验证器（与 _verify_license_multi_region.py 同法）
import app.services.data_access_service as das  # noqa: E402
das.license_validator = validator

from sqlalchemy import select  # noqa: E402
from app.db.session import SessionLocal, set_current_user  # noqa: E402
from app.models.fbf import Fbf  # noqa: E402
from app.models.user import User  # noqa: E402

passed = 0
failed = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  [PASS] {name}")
    else:
        failed += 1
        print(f"  [FAIL] {name} {detail}")


def in_scope(code: str) -> bool:
    return any(code.startswith(c) or c.startswith(code) for c in authorized)


print(f"license: status={result.status.value} codes={authorized}")
check("license VALID", result.status.value == "valid", result.error_message or "")

# ---------------------------------------------------------------------------
# 查询侧：admin（data_scope=all）只受系统授权层约束
# ---------------------------------------------------------------------------
print("\n== 1. 查询侧：全表查询被 scope 过滤 ==")
session = SessionLocal()
try:
    admin = session.scalar(select(User).where(User.username == "admin"))
    check("找到 admin 用户", admin is not None)
    set_current_user(session, admin)
    print(f"  admin data_scope={admin.role.data_scope}")

    # 不加任何区域条件，钩子应自动注入
    rows = session.scalars(select(Fbf)).all()
    print(f"  fbf 返回 {len(rows)} 行")
    bad = [r.fbfbm for r in rows if not r.region_code.startswith(tuple(authorized))]
    check("所有返回行 region_code 命中授权前缀", not bad, f"越权行={bad[:5]}")
    check("行数 > 0（钩子未把数据全滤掉）", len(rows) > 0, f"返回 {len(rows)} 行")

    # 编译 SQL 核对见第 3 节（离线渲染 criteria）

    # -----------------------------------------------------------------------
    # 写入侧：事务内注入，回滚收尾
    # -----------------------------------------------------------------------
    print("\n== 2. 写入侧：before_flush 写闸（事务回滚，不落库） ==")

    def make_fbf(fbfbm: str, region_code: str) -> Fbf:
        return Fbf(
            fbfbm=fbfbm,
            fbffzrxm="测试",
            fzrzjhm="TEST000000",
            fbfdz="测试地址",
            fbfmc="测试发包方",
            fzrzjlx="1",
            yzbm="000000",
            fbfdcy="测试",
            fbfdcrq=datetime(2026, 1, 1),
            tenant_code="150526",
            region_code=region_code,
        )

    # ⛔ before_flush 的 _derive_region_code 会从 fbfbm 反推区域码并覆盖传入值，
    # 因此 fbfbm 本身必须携带目标区域前缀（与真实数据同构）。
    # 2a. 范围外他县行 → 应 403（区域码以 321324 开头）
    try:
        session.add(make_fbf("32132499999999", "321324"))
        session.flush()
        check("范围外行写入被拦截", False, "未抛异常")
    except Exception as exc:  # noqa: BLE001
        code = getattr(exc, "status_code", None)
        check("范围外行写入被拦截（403）", code == 403, f"异常={exc!r}")
        session.rollback()

    # 2b. 邻县镇级行 → 应 403
    try:
        session.add(make_fbf("32132410020100", "321324100"))
        session.flush()
        check("邻县行写入被拦截", False, "未抛异常")
    except Exception as exc:  # noqa: BLE001
        code = getattr(exc, "status_code", None)
        check("邻县行写入被拦截（403）", code == 403, f"异常={exc!r}")
        session.rollback()

    # 2c. 范围内行（fbfbm 以授权码开头）→ 应放行（钩子不误伤），随后回滚
    # ⛔ fbfbm 用测试专用后缀，避免与真实数据主键冲突
    try:
        session.add(make_fbf("15052699999998", "150526"))
        session.flush()
        check("范围内行写入放行", True)
        session.rollback()
    except Exception as exc:  # noqa: BLE001
        check("范围内行写入放行", False, f"意外异常 {exc!r}")
        session.rollback()

    # 2d. 容器行（授权码本身，县级）→ 祖先分支应放行
    try:
        session.add(make_fbf("15052600000000", "150526"))
        session.flush()
        check("容器行（授权码本身）写入放行", True)
        session.rollback()
    except Exception as exc:  # noqa: BLE001
        check("容器行（授权码本身）写入放行", False, f"意外异常 {exc!r}")
        session.rollback()

    # 收尾：确认库里没有本次测试 fbfbm 的残留（精确匹配，避免误伤真实数据）
    test_codes = ("32132499999999", "32132410020100", "15052699999998", "15052600000000")
    leftover = session.scalars(
        select(Fbf).where(Fbf.fbfbm.in_(test_codes))
    ).all()
    check("无测试数据残留", not leftover, f"残留={[r.fbfbm for r in leftover]}")
finally:
    session.close()

# ---------------------------------------------------------------------------
# 离线编译核对：criteria 渲染出的 SQL 确实带 scope 条件
# ---------------------------------------------------------------------------
print("\n== 3. 离线编译核对：scope criteria 渲染 ==")
from sqlalchemy import bindparam, String  # noqa: E402
from sqlalchemy.dialects import postgresql  # noqa: E402
from sqlalchemy.dialects.postgresql import ARRAY  # noqa: E402
from app.db.session import _system_scope_criteria  # noqa: E402

tenant_param = bindparam("sys_tenant_code", value=authorized[0][:6])
patterns_param = bindparam(
    "sys_region_patterns", value=[c + "%" for c in authorized], type_=ARRAY(String)
)
codes_param = bindparam("sys_region_codes", value=authorized, type_=ARRAY(String))
criteria = _system_scope_criteria(Fbf, tenant_param, patterns_param, codes_param)
rendered = str(select(Fbf.fbfbm).where(criteria).compile(dialect=postgresql.dialect()))
check("渲染含 tenant 等值", "tenant_code" in rendered)
check("渲染含 LIKE ANY 区域过滤", "LIKE ANY" in rendered.upper() or "like(any" in rendered.lower(), rendered[:200])
check("渲染含 unnest 祖先分支", "unnest" in rendered.lower())

print(f"\n结果: {passed} 通过, {failed} 失败")
sys.exit(1 if failed else 0)