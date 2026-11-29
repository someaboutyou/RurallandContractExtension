# -*- coding: utf-8 -*-
"""农户扫码门户数据表。

- ``farmer_corrections``：字段级纠错建议（农户只提建议、不直接改库；
  调查员在既有编辑界面处理，判定走 resolve 端点）。
- ``farmer_portal_logs``：匿名访问审计——限频/拖库检测的唯一载体
  （docs/farmer_portal_design.md 第三节），按 IP / 证号哈希聚合查询。

⛔ 两张表都带 TenantScopedMixin：纠错单跟随户的租户与区域（匿名场景下
tenant 由服务端从户数据带出，region 用组区域码；日志无户时填空串，
巡检脚本聚合统计走原生 SQL / skip_tenant_scope，不受全局过滤器影响）。
"""

from datetime import datetime

from sqlalchemy import DateTime, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScopedMixin, TimestampMixin

CORRECTION_STATUS_PENDING = "pending"
CORRECTION_STATUS_ACCEPTED = "accepted"
CORRECTION_STATUS_REJECTED = "rejected"


class FarmerCorrection(TenantScopedMixin, TimestampMixin, Base):
    """一条 = 一个字段的一次纠错建议。

    ⛔ old_value 由服务端提交时读库填充，绝不信任前端传的"原值"。
    ⛔ target_uid / field_key 必须在服务端白名单内（见 farmer_portal_service）。
    """

    __tablename__ = "farmer_corrections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    contractor_uid: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    cbfbm: Mapped[str] = mapped_column(String(18), nullable=False, index=True)
    cbfmc: Mapped[str] = mapped_column(String(50), nullable=False)
    target_table: Mapped[str] = mapped_column(String(32), nullable=False)
    target_uid: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    field_key: Mapped[str] = mapped_column(String(64), nullable=False)
    field_label: Mapped[str] = mapped_column(String(120), nullable=False)
    old_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    new_value: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_files: Mapped[list | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=CORRECTION_STATUS_PENDING, index=True
    )
    applied_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    applied_by_name: Mapped[str | None] = mapped_column(String(50), nullable=True)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    applied_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    change_record_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    submitted_ua: Mapped[str | None] = mapped_column(String(255), nullable=True)


class FarmerPortalLog(TenantScopedMixin, TimestampMixin, Base):
    """匿名访问审计。⛔ 不存证号明文（id_no_hash 前 32 hex），不存原图。"""

    __tablename__ = "farmer_portal_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    event: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    ip: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    id_no_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    contractor_uid: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    result: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(120), nullable=True)
    ua: Mapped[str | None] = mapped_column(String(255), nullable=True)
