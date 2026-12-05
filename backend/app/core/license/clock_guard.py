"""
授权防时钟回拨水位（clock guard）。

威胁模型：限时授权依赖本机时钟判定过期，客户把系统时间回拨即可无限续命。
对策 = 单调时间水位（high-water mark）：每次授权校验成功时记录
max(历史水位, 当前时间)；校验时发现当前时钟比水位倒退超过容忍阈值，
判定篡改（LicenseStatus.CLOCK_TAMPERED，授权锁定）。

双介质冗余存储（单点必被破解）：
  1) DB 单行表 license_clock_watermark（ORM 模型已注册进 app.db.base，
     bootstrap 的 create_all 自动建表，无需手工迁移）；
  2) storage 目录下一个无意义命名、内容带校验和的混淆文件。
读取时取两侧较大值：只回滚一侧（如恢复旧 DB 备份、删掉文件）不清水位。
两份都不存在 = 全新安装，首次校验以当前时间初始化，不误报。

恢复通道（换机重部署等合法场景）：reset_watermark() 清 DB 行与文件，
下一位校验重新初始化。/license/reload?reset_clock=true 走此通道
（require_license_upload_permission 已把关）。

⛔ 本模块不得在模块顶层 import app.db.session：
   session.py 顶层 import license_validator，license_validator 顶层
   import 本模块，顶层再引 session 即循环导入。DB 访问一律函数内延迟导入。
DB/文件任一侧故障均静默降级（记日志返回 None/False），绝不阻塞授权校验主流程。
"""

import hashlib
import logging
import time

from app.paths import STORAGE_DIR

logger = logging.getLogger(__name__)

#: 容忍阈值：当前时间比水位倒退不超过该值视为正常校正（NTP/BIOS 重置）。
#: 攻击者每次最多白嫖该时长，想回拨到"过期前几个月"必然触发检测。
ROLLBACK_TOLERANCE_SECONDS = 24 * 3600

#: 写节流：水位只前进不后退，前进不足该时长时跳过持久化，
#: 避免每个请求都写 DB/文件（validate() 每个请求都会走到）。
WRITE_THROTTLE_SECONDS = 60

# 混淆文件：无意义命名 + 内容为 "epoch 十六进制 + 校验和"。
# 校验和不匹配（手工伪造/半截写入）⇒ 视为不存在，不产生误报。
_WATERMARK_FILE = STORAGE_DIR / "wm_state_0x5c3a"
_OBFUSCATION_SALT = b"rlec-clock-guard-v1"


def _encode_watermark(epoch: int) -> str:
    body = f"{epoch:016x}"
    digest = hashlib.sha256(_OBFUSCATION_SALT + body.encode("ascii")).hexdigest()[:16]
    return body + digest


def _decode_watermark(content: str) -> int | None:
    content = content.strip()
    if len(content) != 32:
        return None
    body, digest = content[:16], content[16:]
    expected = hashlib.sha256(_OBFUSCATION_SALT + body.encode("ascii")).hexdigest()[:16]
    if digest != expected:
        return None
    try:
        return int(body, 16)
    except ValueError:
        return None


# ---------------------------------------------------------------- file side

def _read_file_watermark() -> int | None:
    try:
        content = _WATERMARK_FILE.read_text(encoding="ascii")
    except OSError:
        return None
    return _decode_watermark(content)


def _write_file_watermark(epoch: int) -> bool:
    try:
        _WATERMARK_FILE.parent.mkdir(parents=True, exist_ok=True)
        _WATERMARK_FILE.write_text(_encode_watermark(epoch), encoding="ascii")
        return True
    except OSError:
        logger.warning("时钟水位写入失败（文件侧）：%s", _WATERMARK_FILE, exc_info=True)
        return False


# ---------------------------------------------------------------- db side

def _read_db_watermark() -> int | None:
    return _db_watermark_op(read=True)


def _write_db_watermark(epoch: int) -> bool:
    return _db_watermark_op(read=False, epoch=epoch)


def _db_watermark_op(read: bool, epoch: int = 0) -> int | None | bool:
    """DB 侧读写统一入口；任何故障静默降级（读→None，写→False）。"""
    try:
        # 延迟导入打破循环：session.py 顶层 import license_validator → 本模块
        from sqlalchemy import select

        from app.db.session import SessionLocal
        from app.models.license_clock import LicenseClockWatermark

        db = SessionLocal()
        try:
            # ⛔ 必须带 skip_tenant_scope：本表不是 TenantScopedMixin，但全局
            # do_orm_execute 钩子对所有 SELECT 都会构造 with_loader_criteria
            # （内含 PG 专用 unnest/any_），不带该选项时在非 PG 方言下构造即炸。
            row = db.execute(
                select(LicenseClockWatermark)
                .where(LicenseClockWatermark.id == 1)
                .execution_options(skip_tenant_scope=True)
            ).scalar_one_or_none()
            if read:
                return int(row.watermark_epoch) if row is not None else None
            if row is None:
                db.add(LicenseClockWatermark(id=1, watermark_epoch=epoch))
            else:
                row.watermark_epoch = epoch
            db.commit()
            return True
        finally:
            db.close()
    except Exception:
        if read:
            return None
        logger.warning("时钟水位写入失败（DB 侧）", exc_info=True)
        return False


# ---------------------------------------------------------------- public API

# 进程内水位缓存：validate() 每个请求都会走 check_clock，两介质（尤其 DB）
# 每请求读一次的 I/O 开销不可接受。进程存活期间内存水位即为权威——
# 它只会 >= 加载时介质里的值，回拨检测语义不变；跨进程/跨重启的持久性
# 仍由双介质落盘保证（下次启动时加载）。
_mem_watermark: int | None = None
_mem_loaded = False


def _ensure_mem_loaded() -> None:
    """首次访问时从两介质加载水位（取较大值）。"""
    global _mem_watermark, _mem_loaded
    if _mem_loaded:
        return
    candidates = [
        value
        for value in (_read_file_watermark(), _read_db_watermark())
        if value is not None
    ]
    _mem_watermark = max(candidates) if candidates else None
    _mem_loaded = True


def get_watermark() -> int | None:
    """有效水位；两介质与内存均为空时返回 None（全新安装）。"""
    _ensure_mem_loaded()
    return _mem_watermark


def check_clock(now_epoch: float | None = None) -> tuple[bool, str]:
    """检测当前时钟是否相对水位倒退超过容忍阈值。

    Returns:
        (is_tampered, detail)：tampered 时 detail 为可直接展示给用户的文案。
    """
    now_epoch = time.time() if now_epoch is None else now_epoch
    watermark = get_watermark()
    if watermark is None:
        return False, ""
    if now_epoch < watermark - ROLLBACK_TOLERANCE_SECONDS:
        delta_days = (watermark - now_epoch) / 86400
        seen = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(watermark))
        return True, (
            f"检测到服务器时钟回拨约 {delta_days:.1f} 天"
            f"（系统最后运行时间 {seen}），授权已锁定。"
            "请将服务器时间校正为当前正确时间后重试；"
            "如属换机重部署，请联系管理员执行水位复位。"
        )
    return False, ""


def update_watermark(now_epoch: float | None = None, force: bool = False) -> None:
    """推进水位（只前进不后退）。

    Args:
        now_epoch: 当前时间（epoch 秒），缺省取系统时钟。
        force: 跳过写节流（回归脚本/水位复位后的首写使用）。
    """
    now_epoch = time.time() if now_epoch is None else int(now_epoch)
    epoch = int(now_epoch)

    global _mem_watermark
    _ensure_mem_loaded()
    current = _mem_watermark
    if current is not None and epoch <= current:
        return
    if not force and current is not None and epoch - current < WRITE_THROTTLE_SECONDS:
        return

    # 内存即时生效；两侧独立尽力落盘，任一侧失败不影响另一侧
    # （下次启动加载时取 max 兜底）。
    _mem_watermark = epoch
    _write_file_watermark(epoch)
    _write_db_watermark(epoch)


def reset_watermark() -> None:
    """清空两介质水位（换机重部署等合法场景的恢复通道）。

    下一次 update_watermark 会以当前时间重新初始化。
    """
    global _mem_watermark, _mem_loaded
    try:
        _WATERMARK_FILE.unlink()
    except OSError:
        pass
    try:
        from sqlalchemy import delete, select

        from app.db.session import SessionLocal
        from app.models.license_clock import LicenseClockWatermark

        db = SessionLocal()
        try:
            db.execute(
                delete(LicenseClockWatermark).where(
                    LicenseClockWatermark.id == 1
                )
            )
            db.commit()
        finally:
            db.close()
    except Exception:
        logger.warning("时钟水位复位失败（DB 侧）", exc_info=True)
    _mem_watermark = None
    _mem_loaded = True
