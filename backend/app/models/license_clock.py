from sqlalchemy import BigInteger, Integer
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class LicenseClockWatermark(Base, TimestampMixin):
    """授权防时钟回拨水位（单行表，id 恒为 1）。

    记录系统曾经出现过的最大时间（epoch 秒）。授权校验发现当前时钟
    比水位倒退超过容忍阈值（clock_guard.ROLLBACK_TOLERANCE_SECONDS）时，
    判定 CLOCK_TAMPERED。与 storage 目录下的混淆文件（clock_guard 写入）
    互为冗余，读取时取两侧较大值——只回滚一侧（如恢复旧 DB 备份）不清水位。
    """

    __tablename__ = "license_clock_watermark"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    watermark_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
