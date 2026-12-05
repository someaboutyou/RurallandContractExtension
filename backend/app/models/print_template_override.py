from sqlalchemy import String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class PrintTemplateOverride(Base, TimestampMixin):
    """打印模板区域变体（2026-12-02 模板多元化）。

    各地版式可能不一致：同一模板 key（如 ``contract``）允许按**镇 / 县**行政区
    代码存一份变体内容，打印/导出时按「镇码+key → 县码+key → 默认母版」解析。

    设计口径：
    - 默认母版仍留在 ``app/templates/*.html``（随包分发、升级安全）；
    - 变体存 DB（升级不覆盖、随库备份还原）；
    - 不挂 ``TenantScopedMixin``：region_code 全局唯一且变体按区域解析，
      不参与租户/数据权限过滤（管理入口走 ``contract_templates.manage`` 权限）。
    """

    __tablename__ = "print_template_overrides"
    __table_args__ = (
        UniqueConstraint(
            "region_code", "template_key",
            name="uq_print_template_overrides_region_key",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    region_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    template_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
