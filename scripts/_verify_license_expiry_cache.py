# -*- coding: utf-8 -*-
"""验证限时授权到期后缓存不吞掉过期判定（修复回归）。

场景：授权文件 (mtime, size) 不变时，validate() 命中缓存。
修复前：缓存结果 VALID 会一直返回，到期后系统仍可用（须重启才失效）。
修复后：缓存命中且上次 VALID 时先核对 expires_at，过期立即返回 EXPIRED。

用法（须用 runtime/windows/python/python.exe，依赖 cryptography）：
    runtime\\windows\\python\\python.exe scripts\\_verify_license_expiry_cache.py
"""

import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

# 离线脚本：先设环境变量再 import app（项目约定）
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")

from app.core.license.license_validator import LicenseValidator  # noqa: E402
from app.core.license.license_models import LicenseStatus  # noqa: E402
from app.core.license.machine_fingerprint import get_machine_fingerprint  # noqa: E402

# 签发端（私钥在 Lic 项目内嵌）
LIC_ROOT = Path(r"E:\Work\RurallandContractExtensionLic")
sys.path.insert(0, str(LIC_ROOT))
from src.crypto_utils import crypto  # noqa: E402

TMP_DIR = ROOT / "runtime" / ".state" / "license_expiry_test"
TMP_DIR.mkdir(parents=True, exist_ok=True)
LICENSE_PATH = TMP_DIR / "license.dat"

FP = get_machine_fingerprint()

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


def write_license(expires_at: datetime) -> None:
    """用签发端私钥造一份绑定本机的授权（含 expires_at 时间戳）。"""
    data = crypto.create_license_file(
        machine_fingerprint=FP,
        region_code="321324",
        region_name="泗洪县",
        issued_at_timestamp=int(datetime.now().timestamp()),
        expires_at_timestamp=int(expires_at.timestamp()),
        features=["survey", "request", "contract"],
    )
    LICENSE_PATH.write_bytes(data)


print("== 1. 未到期：VALID ==")
write_license(datetime.now() + timedelta(seconds=60))
v = LicenseValidator(LICENSE_PATH)
r1 = v.validate()
check("首次校验 VALID", r1.status == LicenseStatus.VALID, f"实际={r1.status.value}")
r2 = v.validate()
check("缓存命中仍 VALID", r2.status == LicenseStatus.VALID, f"实际={r2.status.value}")

print("== 2. 到期但文件未变：应立即 EXPIRED（修复点）==")
write_license(datetime.now() + timedelta(seconds=2))
v2 = LicenseValidator(LICENSE_PATH)
r3 = v2.validate()
check("未到期时 VALID", r3.status == LicenseStatus.VALID, f"实际={r3.status.value}")
time.sleep(3)
r4 = v2.validate()  # 文件 (mtime,size) 未变，走缓存路径
check("到期后缓存命中也判 EXPIRED", r4.status == LicenseStatus.EXPIRED,
      f"实际={r4.status.value}（修复前会返回 valid）")

print("== 3. 签发即为过去时间：EXPIRED ==")
write_license(datetime.now() - timedelta(days=1))
v3 = LicenseValidator(LICENSE_PATH)
r5 = v3.validate()
check("过去时间 EXPIRED", r5.status == LicenseStatus.EXPIRED, f"实际={r5.status.value}")

print("== 4. 永久授权（无 expires_at）：VALID ==")
data = crypto.create_license_file(
    machine_fingerprint=FP,
    region_code="321324",
    region_name="泗洪县",
    issued_at_timestamp=int(datetime.now().timestamp()),
    expires_at_timestamp=None,
    features=["survey", "request", "contract"],
)
LICENSE_PATH.write_bytes(data)
v4 = LicenseValidator(LICENSE_PATH)
r6 = v4.validate()
check("永久授权 VALID", r6.status == LicenseStatus.VALID, f"实际={r6.status.value}")

print(f"\n结果: {passed} 通过, {failed} 失败")
sys.exit(1 if failed else 0)
