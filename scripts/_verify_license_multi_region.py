# -*- coding: utf-8 -*-
"""验证多区域软件授权（license）方案 B（2026-12-05）。

覆盖面：
  1. 旧格式授权文件（JSON 只有 region_code 单值）→ 完全兼容，region_codes 回退 [region_code]；
  2. 新格式多区域码（region_codes 列表）→ VALID，主码在前；
  3. 非法区域码（长度不对 / region_codes 非列表）→ INVALID_FORMAT，不放行；
  4. data_access_service：get_system_region_codes / get_system_region_code；
  5. 越权拦截：ensure_code_in_scope 任一授权码前缀命中放行、范围外 403；
     ensure_import_batch_region_in_scope 容器（县）放宽口径；
  6. land_parcel_repository._scope_conditions 手写 SQL：多 pattern OR + 租户收窄；
  7. session.py：系统层 scope criteria 编译（unnest/column_valued 渲染）+ 写闸多区域；
  8. 授权工具端：逗号字符串拆码、跨县拒绝、多码文件可被后端验证器接受。

隔离性：授权文件与水位全部落在 runtime/.state 临时目录，DB 指向临时 sqlite，
不触碰真实 backend/storage/license.dat 与 PG。

用法（须用 runtime/windows/python/python.exe，依赖 cryptography）：
    runtime\\windows\\python\\python.exe scripts\\_verify_license_multi_region.py
"""

import os
import struct
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

TMP_DIR = ROOT / "runtime" / ".state" / "license_multi_region_test"
TMP_DIR.mkdir(parents=True, exist_ok=True)

# ⛔ 离线脚本隔离：DB 指向临时 sqlite（session.py 在 import 时用
# Settings.sqlalchemy_database_uri 建 engine，必须在其之前替换）。
os.environ.setdefault("JWT_SECRET_KEY", os.urandom(32).hex())

from app.core.config import Settings  # noqa: E402

_SQLITE_PATH = TMP_DIR / "multi_region_test.db"
Settings.sqlalchemy_database_uri = property(
    lambda self: f"sqlite:///{_SQLITE_PATH.as_posix()}"
)

from app.db.base import Base  # noqa: E402
from app.db.session import engine, _system_scope_criteria, _region_in_write_scope, _regions_in_write_scope  # noqa: E402

Base.metadata.create_all(bind=engine)

from app.core.license import clock_guard  # noqa: E402
from app.core.license.license_models import LicenseStatus  # noqa: E402
from app.core.license.license_validator import LicenseValidator  # noqa: E402
from app.core.license.machine_fingerprint import get_machine_fingerprint  # noqa: E402

# ⛔ 文件侧打桩：不写真实 backend/storage 的水位文件
clock_guard._WATERMARK_FILE = TMP_DIR / "wm_state_0x5c3a"
clock_guard.reset_watermark()

# 签发端（私钥在 Lic 项目内嵌）
LIC_ROOT = Path(r"E:\Work\RurallandContractExtensionLic")
sys.path.insert(0, str(LIC_ROOT))
from src import license_generator as lg  # noqa: E402
from src.crypto_utils import crypto  # noqa: E402
from src.database import LicenseDatabase  # noqa: E402

# ⛔ 打桩工具端记录库：不污染真实 licenses.db
lg.db = LicenseDatabase(TMP_DIR / "tool_records.db")

FP = get_machine_fingerprint()

# 多区域授权码：同县（321324 泗洪县）的三个镇 + 县码本身做对照
COUNTY = "321324"
TOWNS = ["321324100", "321324101", "321324102"]
OTHER_TOWN = "321324999"       # 同县未授权镇
OTHER_COUNTY = "321302"        # 他县（宿迁市辖区）
VILLAGE_UNDER_T1 = "321324100001"  # 授权镇 1 下的村
VILLAGE_UNDER_T2 = "321324101002"  # 授权镇 2 下的村
VILLAGE_OTHER = "321324999003"     # 未授权镇下的村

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


def expect_403(name: str, fn, *args, **kwargs) -> None:
    try:
        fn(*args, **kwargs)
        check(name, False, "未抛 403")
    except Exception as exc:
        code = getattr(exc, "status_code", None)
        check(name, code == 403, f"异常={exc!r}")


def write_license_bytes(data: bytes, name: str = "license.dat") -> Path:
    # ⛔ 每个用例独立文件：LicenseValidator 按 (mtime_ns, size) 失效缓存重读磁盘，
    # 共用同一路径会让前序用例的实例读到后续用例的坏文件（首轮实测踩过）。
    path = TMP_DIR / name
    path.write_bytes(data)
    return path


def make_old_format(region_code: str, expires_days: int = 365) -> bytes:
    """手工构造**旧格式**授权文件：JSON 只有 region_code，无 region_codes 键。"""
    license_data = {
        "machine_fingerprint": FP,
        "region_code": region_code,
        "region_name": "旧格式单区域",
        "issued_at": int(datetime.now().timestamp()),
        "expires_at": int((datetime.now() + timedelta(days=expires_days)).timestamp()),
        "version": 1,
        "features": ["survey", "request", "contract"],
    }
    import json

    data_json = json.dumps(license_data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    signature = crypto.sign_data(data_json)
    return b"RLEC" + b"\x01" + struct.pack(">I", len(data_json)) + data_json + signature


def make_new_format(region_code: str, region_codes: list, fingerprint: str | None = None) -> bytes:
    license_data = {
        "machine_fingerprint": fingerprint or FP,
        "region_code": region_code,
        "region_codes": region_codes,
        "region_name": "新格式多区域",
        "issued_at": int(datetime.now().timestamp()),
        "expires_at": int((datetime.now() + timedelta(days=365)).timestamp()),
        "version": 1,
        "features": ["survey", "request", "contract"],
    }
    import json

    data_json = json.dumps(license_data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    signature = crypto.sign_data(data_json)
    return b"RLEC" + b"\x01" + struct.pack(">I", len(data_json)) + data_json + signature


# ---------------------------------------------------------------------------
print("== 1. 旧格式授权（只有 region_code）→ 兼容 ==")
old_path = write_license_bytes(make_old_format(COUNTY), "old_single.dat")
v_old = LicenseValidator(old_path)
r = v_old.validate()
check("旧格式 VALID", r.status == LicenseStatus.VALID, f"实际={r.status.value} {r.error_message}")
check("region_codes 回退单元素", v_old.get_authorized_region_codes() == [COUNTY],
      f"实际={v_old.get_authorized_region_codes()}")
check("get_authorized_region_code 兼容", v_old.get_authorized_region_code() == COUNTY)

print("== 2. 新格式多区域码 → VALID ==")
multi_path = write_license_bytes(make_new_format(TOWNS[0], TOWNS), "multi.dat")
v_multi = LicenseValidator(multi_path)
r = v_multi.validate()
check("多区域 VALID", r.status == LicenseStatus.VALID, f"实际={r.status.value} {r.error_message}")
check("region_codes 保序且主码在前", v_multi.get_authorized_region_codes() == TOWNS,
      f"实际={v_multi.get_authorized_region_codes()}")
check("主码 = region_code = 第一项", r.license_info.region_code == TOWNS[0])

print("== 3. 非法授权码 → INVALID_FORMAT 不放行 ==")
bad_len_path = write_license_bytes(make_new_format(TOWNS[0], [TOWNS[0], "32132"]), "bad_len.dat")
v_bad = LicenseValidator(bad_len_path)
check("5 位码被拒", v_bad.validate().status == LicenseStatus.INVALID_FORMAT,
      f"实际={v_bad.validate().status.value}")
bad_type_path = write_license_bytes(make_new_format(TOWNS[0], "321324100,321324101"), "bad_type.dat")
v_bad2 = LicenseValidator(bad_type_path)
check("region_codes 非列表被拒", v_bad2.validate().status == LicenseStatus.INVALID_FORMAT,
      f"实际={v_bad2.validate().status.value}")

print("== 4. data_access_service 系统授权码列表 ==")
import app.services.data_access_service as das  # noqa: E402

das.license_validator = v_multi  # 打桩：数据面全部走多区域授权文件
check("get_system_region_codes", das.data_access_service.get_system_region_codes() == TOWNS,
      f"实际={das.data_access_service.get_system_region_codes()}")
check("get_system_region_code 取主码", das.data_access_service.get_system_region_code() == TOWNS[0])

das.license_validator = v_old  # 单区域口径（⛔ 必须打在模块属性上：方法读模块全局，实例属性无效）
check("旧格式下 get_system_region_codes 单元素",
      das.data_access_service.get_system_region_codes() == [COUNTY],
      f"实际={das.data_access_service.get_system_region_codes()}")
das.license_validator = v_multi  # 恢复多区域

print("== 5. 越权拦截：任一授权码前缀命中放行，范围外 403 ==")
service = das.data_access_service
super_user = SimpleNamespace(role=SimpleNamespace(data_scope="all"))  # 只测系统授权层
service.ensure_code_in_scope(super_user, VILLAGE_UNDER_T1)
check("授权镇1下村码放行", True)
service.ensure_code_in_scope(super_user, VILLAGE_UNDER_T2)
check("授权镇2下村码放行", True)
service.ensure_code_in_scope(super_user, TOWNS[2])
check("授权镇码本身放行", True)
expect_403("同县未授权镇码 403", service.ensure_code_in_scope, super_user, OTHER_TOWN)
expect_403("未授权镇下村码 403", service.ensure_code_in_scope, super_user, VILLAGE_OTHER)
expect_403("他县码 403", service.ensure_code_in_scope, super_user, OTHER_COUNTY)

service.ensure_import_batch_region_in_scope(super_user, COUNTY)
check("县级容器批次放行（父子放宽）", True)
expect_403("邻镇批次 403", service.ensure_import_batch_region_in_scope, super_user, OTHER_TOWN)
service.ensure_region_filter_in_scope(super_user, COUNTY)
check("只读筛选县级值放行", True)

print("== 6. land_parcel_repository._scope_conditions 多 pattern ==")
from app.repositories.land_parcel_repository import land_parcel_repository as repo  # noqa: E402

frag, params = repo._scope_conditions(current_user=None)
check("片段以 AND 开头", frag.startswith(" AND "), frag)
check("租户收窄到县", params.get("scope_tenant_code") == COUNTY, f"实际={params}")
check("三个 LIKE pattern", all(f"scope_region_{i}" in params for i in range(3)), f"实际={params}")
check("pattern 之间 OR 连接", " OR " in frag, frag)
check("pattern 带前缀通配", params.get("scope_region_0") == TOWNS[0] + "%")
frag_dk, params_dk = repo._scope_conditions(current_user=None, alias="dk")
check("alias 生效", "dk.region_code LIKE :scope_region_0" in frag_dk and "dk.tenant_code" in frag_dk, frag_dk)

print("== 7. session.py 系统层 criteria 编译 + 写闸 ==")
from sqlalchemy import bindparam, select, String  # noqa: E402
from sqlalchemy.dialects import postgresql  # noqa: E402
from sqlalchemy.dialects.postgresql import ARRAY  # noqa: E402
from sqlalchemy.orm import with_loader_criteria  # noqa: E402
from app.models.base import TenantScopedMixin  # noqa: E402
from app.models.data_import import DataImportBatch  # noqa: E402

tenant_param = bindparam("sys_tenant_code", value=COUNTY)
patterns_param = bindparam("sys_region_patterns", value=[c + "%" for c in TOWNS], type_=ARRAY(String))
codes_param = bindparam("sys_region_codes", value=TOWNS, type_=ARRAY(String))

criteria = _system_scope_criteria(DataImportBatch, tenant_param, patterns_param, codes_param)
rendered = str(select(DataImportBatch.id).where(criteria).compile(dialect=postgresql.dialect()))
check("criteria 编译成功（unnest/column_valued 渲染）", "unnest" in rendered, rendered[:200])
check("多 pattern any_ 渲染", "ANY" in rendered.upper(), rendered[:300])
check("租户等值渲染", "tenant_code" in rendered, rendered[:300])

# with_loader_criteria 全链路挂载（lambda 形参 cls 注入编译）
stmt = select(DataImportBatch.id).options(
    with_loader_criteria(
        TenantScopedMixin,
        lambda cls: _system_scope_criteria(cls, tenant_param, patterns_param, codes_param),
        include_aliases=True,
    )
)
try:
    str(stmt.compile(dialect=postgresql.dialect()))
    check("with_loader_criteria 挂载编译成功", True)
except Exception as exc:  # noqa: BLE001
    check("with_loader_criteria 挂载编译成功", False, f"{exc!r}")

check("写闸：授权镇下村放行", _region_in_write_scope(VILLAGE_UNDER_T1, TOWNS[0]))
check("写闸：县级容器放行（祖先）", _region_in_write_scope(COUNTY, TOWNS[0]))
check("写闸：邻镇拦截", not _region_in_write_scope(OTHER_TOWN, TOWNS[0]))
check("多区域写闸：镇2村放行", _regions_in_write_scope(VILLAGE_UNDER_T2, TOWNS))
check("多区域写闸：邻镇仍拦截", not _regions_in_write_scope(OTHER_TOWN, TOWNS))
check("多区域写闸：他县拦截", not _regions_in_write_scope(OTHER_COUNTY, TOWNS))

print("== 8. 授权工具端：拆码 / 同县校验 / 跨县拒绝 ==")
check("逗号字符串拆码", lg.parse_region_codes("321324100，321324101 321324102") == TOWNS,
      f"实际={lg.parse_region_codes('321324100，321324101 321324102')}")
check("列表输入原样", lg.parse_region_codes(TOWNS) == TOWNS)
ok, msg = lg.validate_region_codes(TOWNS)
check("同县多镇通过", ok and "多区域" in msg, f"实际={ok} {msg}")
ok, msg = lg.validate_region_codes([COUNTY, OTHER_COUNTY])
check("跨县拒绝", not ok and "同一区县" in msg, f"实际={ok} {msg}")
ok, msg = lg.validate_region_codes([TOWNS[0], "32132"])
check("含非法长度拒绝", not ok, f"实际={ok} {msg}")
ok, msg = lg.validate_region_codes([])
check("空列表拒绝", not ok, f"实际={ok} {msg}")

print("== 9. 工具端生成多区域授权文件 → 后端验证器接受 ==")
tool_multi_path = TMP_DIR / "tool_multi.dat"
ok, msg, data = lg.generate_license(
    machine_fingerprint=FP,
    region_code=",".join(TOWNS),
    region_name="多区域验收",
    expires_days=365,
    operator="verify",
    remark="multi-region verify",
    output_path=str(tool_multi_path),
)
check("工具生成成功", ok, msg)
v_tool = LicenseValidator(tool_multi_path)
r = v_tool.validate()
check("后端验证器 VALID", r.status == LicenseStatus.VALID, f"实际={r.status.value} {r.error_message}")
check("工具产物 region_codes 一致", v_tool.get_authorized_region_codes() == TOWNS,
      f"实际={v_tool.get_authorized_region_codes()}")

ok2, msg2, _ = lg.generate_license(
    machine_fingerprint=FP,
    region_code=[COUNTY, OTHER_COUNTY],
    region_name="跨县应拒绝",
)
check("工具拒绝跨县生成", not ok2, msg2)

print("== 10. 授权失效口径不变 ==")
das.license_validator = LicenseValidator(TMP_DIR / "not_exist.dat")
check("无授权 → get_system_region_codes 空",
      das.data_access_service.get_system_region_codes() == [])
# 授权失效时系统层不抛 403（与改造前口径一致：系统码为空 → 跳过区域检查，
# 兜底是 LicenseCheckMiddleware 整站拦截）；这里只验证不误伤放行逻辑。
try:
    das.data_access_service.ensure_code_in_scope(super_user, COUNTY)
    check("无授权 → ensure_code_in_scope 不由系统层误判", True)
except Exception as exc:  # noqa: BLE001
    check("无授权 → ensure_code_in_scope 不由系统层误判", False, f"意外异常 {exc!r}")

print(f"\n结果: {passed} 通过, {failed} 失败")
sys.exit(1 if failed else 0)
