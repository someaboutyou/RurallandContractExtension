# -*- coding: utf-8 -*-
"""验证授权防时钟回拨水位（clock_guard）回归。

场景：限时授权依赖本机时钟判定过期，客户把系统时间回拨即可无限续命。
防线 = 单调时间水位（DB 单行表 + storage 混淆文件双介质，读取取 max）：
  - 时钟倒退超过容忍阈值（24h）→ validate() 返回 CLOCK_TAMPERED；
  - 倒退幅度在容忍阈值内 → 正常放行（吸收 NTP 校正/BIOS 重置）；
  - 只回滚一侧介质（恢复旧 DB 备份 / 删文件）→ 水位仍在，照样检出；
  - 水位文件被伪造/破坏 → 校验和不匹配，视为不存在，不误报；
  - reset_watermark() → 恢复通道，重新以当前时间初始化。

隔离性：文件侧打桩到 runtime/.state 临时目录，DB 侧用临时 sqlite
（import app.db.session 前替换 Settings.sqlalchemy_database_uri），
不触碰真实 backend/storage 与 PG。

用法（须用 runtime/windows/python/python.exe，依赖 cryptography）：
    runtime\\windows\\python\\python.exe scripts\\_verify_clock_rollback.py
"""

import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

TMP_DIR = ROOT / "runtime" / ".state" / "license_clock_test"
TMP_DIR.mkdir(parents=True, exist_ok=True)

# ⛔ 离线脚本隔离：DB 指向临时 sqlite（session.py 在 import 时用
# Settings.sqlalchemy_database_uri 建 engine，必须在其之前替换）。
# 本地 .env 有真实 JWT 密钥可过 fail-fast；缺省时补一个仅测试用随机值。
os.environ.setdefault("JWT_SECRET_KEY", os.urandom(32).hex())

from app.core.config import Settings  # noqa: E402

_SQLITE_PATH = TMP_DIR / "clock_test.db"
Settings.sqlalchemy_database_uri = property(
    lambda self: f"sqlite:///{_SQLITE_PATH.as_posix()}"
)

from app.db.base import Base  # noqa: E402
from app.db.session import SessionLocal, engine  # noqa: E402

Base.metadata.create_all(bind=engine)

from app.core.license import clock_guard  # noqa: E402
from app.core.license.license_models import LicenseStatus  # noqa: E402
from app.core.license.license_validator import LicenseValidator  # noqa: E402
from app.core.license.machine_fingerprint import get_machine_fingerprint  # noqa: E402

# ⛔ 文件侧打桩：不写真实 backend/storage 的水位文件
clock_guard._WATERMARK_FILE = TMP_DIR / "wm_state_0x5c3a"

# 签发端（私钥在 Lic 项目内嵌）
LIC_ROOT = Path(r"E:\Work\RurallandContractExtensionLic")
sys.path.insert(0, str(LIC_ROOT))
from src.crypto_utils import crypto  # noqa: E402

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
    data = crypto.create_license_file(
        machine_fingerprint=FP,
        region_code="321324",
        region_name="泗洪县",
        issued_at_timestamp=int(datetime.now().timestamp()),
        expires_at_timestamp=int(expires_at.timestamp()),
        features=["survey", "request", "contract"],
    )
    LICENSE_PATH.write_bytes(data)


NOW = time.time()

print("== 1. 全新安装：无水位 → VALID，且校验成功后写入双介质 ==")
clock_guard.reset_watermark()
write_license(datetime.now() + timedelta(days=365))
v = LicenseValidator(LICENSE_PATH)
r = v.validate()
check("首次校验 VALID", r.status == LicenseStatus.VALID, f"实际={r.status.value}")
wm = clock_guard.get_watermark()
check("水位已写入", wm is not None and wm >= NOW - 60, f"水位={wm} now={NOW}")
check("文件侧已写入", clock_guard._read_file_watermark() is not None)
check("DB 侧已写入", clock_guard._read_db_watermark() is not None)

print("== 2. 时钟回拨 3 天（> 容忍阈值 24h）→ CLOCK_TAMPERED ==")
clock_guard.update_watermark(NOW + 3 * 86400, force=True)
r = v.validate()
check("回拨检出 CLOCK_TAMPERED", r.status == LicenseStatus.CLOCK_TAMPERED,
      f"实际={r.status.value}")
check("文案含回拨天数", "回拨" in (r.error_message or ""))

print("== 3. 时钟回拨 2 小时（< 容忍阈值）→ 放行 ==")
# ⛔ 不能用 update_watermark 构造本场景：水位只前进不后退（设计如此），
# 从 NOW+3d 挪回 NOW+2h 会被拒绝。直接写两介质模拟"水位停在 2 小时后"。
clock_guard._write_file_watermark(int(NOW + 2 * 3600))
clock_guard._write_db_watermark(int(NOW + 2 * 3600))
clock_guard._mem_loaded = False  # 打破进程内缓存，模拟重启后从介质加载
r = v.validate()
check("容忍阈值内 VALID", r.status == LicenseStatus.VALID, f"实际={r.status.value}")

print("== 4. 单侧介质回滚 → 仍检出（取两介质较大值）==")
# 绕过内存缓存直接写介质后，强制下次访问重新加载（模拟进程重启后的介质状态）
clock_guard._write_file_watermark(int(NOW + 3 * 86400))   # 文件侧"未回滚"
clock_guard._write_db_watermark(int(NOW - 100 * 86400))   # DB 侧被旧备份回滚
clock_guard._mem_loaded = False
r = v.validate()
check("DB 侧回滚仍 CLOCK_TAMPERED", r.status == LicenseStatus.CLOCK_TAMPERED,
      f"实际={r.status.value}")
clock_guard._write_file_watermark(int(NOW - 100 * 86400))  # 文件侧被删/重置
clock_guard._write_db_watermark(int(NOW + 3 * 86400))      # DB 侧仍在
clock_guard._mem_loaded = False
r = v.validate()
check("文件侧丢失仍 CLOCK_TAMPERED", r.status == LicenseStatus.CLOCK_TAMPERED,
      f"实际={r.status.value}")

print("== 5. 水位文件被伪造/破坏 → 视为不存在，不误报 ==")
clock_guard._WATERMARK_FILE.write_text("deadbeef" * 4, encoding="ascii")
clock_guard._mem_loaded = False
wm = clock_guard.get_watermark()
check("伪造文件被忽略", wm == int(NOW + 3 * 86400), f"水位={wm}（应取 DB 侧 {int(NOW + 3 * 86400)}）")

print("== 6. 复位后恢复 VALID（恢复通道）==")
clock_guard.reset_watermark()
check("复位后无水位", clock_guard.get_watermark() is None)
r = v.validate()
check("复位后 VALID", r.status == LicenseStatus.VALID, f"实际={r.status.value}")
check("复位后水位重新初始化", clock_guard.get_watermark() is not None)

print("== 7. 写节流：水位前进不足 60s 时跳过持久化 ==")
wm_before = clock_guard.get_watermark()
clock_guard.update_watermark((wm_before or 0) + 30)  # 不带 force
check("节流生效，水位未推进", clock_guard.get_watermark() == wm_before)
clock_guard.update_watermark((wm_before or 0) + 30, force=True)
check("force 跳过节流", (clock_guard.get_watermark() or 0) >= (wm_before or 0) + 30)

print("== 8. 水位只前进不后退 ==")
clock_guard.update_watermark(NOW - 100 * 86400, force=True)
check("过去时间不回退水位", (clock_guard.get_watermark() or 0) >= wm_before + 30 - 5)

print(f"\n结果: {passed} 通过, {failed} 失败")
sys.exit(1 if failed else 0)
