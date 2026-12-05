# -*- coding: utf-8 -*-
"""农户扫码门户服务：按证号找户 → 白名单 DTO → 字段级纠错建议。

三条铁律（docs/farmer_portal_design.md）：

1. **户只从会话来**：profile / corrections 一律不接受前端传入的户定位参数，
   只认 ``X-Farmer-Token`` 的 ``sub``（contractor_uid）。cbfbm 跨批次不唯一。
2. **字段白名单**：纠错的 (target_table, field_key) 必须在 ``FIELD_WHITELIST``
   内，且 target_uid 必须真实属于该户；白名单外的整单拒绝——不给农户
   碰 tenant_code / contractor_uid 这类系统字段的任何入口。
3. **old_value 服务端读库**：农户伪造"原值"的通道必须堵死。

匿名查询的越权防线分层：ORM 全局过滤器按 license 授权区域限制 SELECT
（匿名会话同样生效）→ 本服务白名单 DTO → 限频与统一文案在端点层。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path

from fastapi import HTTPException, status
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.license import license_validator
from app.models.farmer_portal import (
    CORRECTION_STATUS_ACCEPTED,
    CORRECTION_STATUS_PENDING,
    CORRECTION_STATUS_REJECTED,
    FarmerCorrection,
    FarmerPortalLog,
)
from app.models.survey import SurveyCbdkxxResult, SurveyCbfJtcyResult, SurveyCbfResult, SurveyDkResult
from app.repositories.contractor_repository import contractor_repository
from app.services.contractor_service import contractor_service
from app.services.ocr_service import validate_id_no

MAX_EVIDENCE_FILES = 5
MAX_EVIDENCE_BYTES = 5 * 1024 * 1024
_EVIDENCE_TYPES = {"image/jpeg": ".jpg", "image/png": ".png"}


class FarmerPortalError(HTTPException):
    """业务拒绝（找户失败/限频/白名单校验）。文案统一，不透露内部差异。"""


# ---------------------------------------------------------------------------
# 字段白名单：(target_table, field_key) -> 中文标签
# ---------------------------------------------------------------------------

FIELD_WHITELIST: dict[tuple[str, str], str] = {
    ("survey_cbf_result", "cbfmc"): "承包方名称（户主姓名）",
    ("survey_cbf_result", "cbfzjhm"): "户主证件号码",
    ("survey_cbf_result", "lxdh"): "联系电话",
    ("survey_cbf_result", "cbfdz"): "承包方地址",
    ("survey_cbf_result", "yzbm"): "邮政编码",
    ("survey_cbf_jtcy_result", "cyxm"): "成员姓名",
    ("survey_cbf_jtcy_result", "cyzjhm"): "成员证件号码",
    ("survey_cbf_jtcy_result", "yhzgx"): "与户主关系",
    ("survey_cbf_jtcy_result", "cybzsm"): "备注说明",
    ("survey_dk_result", "dkmc"): "地块名称",
    ("survey_dk_result", "scmj"): "实测面积（亩）",
    ("survey_dk_result", "dkdz"): "东至",
    ("survey_dk_result", "dkxz"): "西至",
    ("survey_dk_result", "dknz"): "南至",
    ("survey_dk_result", "dkbz"): "北至",
}

# 特殊纠错项：不是改某个字段，而是一条“结构性建议”
#   __missing_member__：农户说家里少了个人 → new_value = JSON {name,idNo,relation}
#   __head_wrong__   ：农户说户主不是这个人 → new_value = JSON {name,idNo}
# 调查员在弹窗里看到后手工处理（成员页手工新增/改户主），然后点“已处理”闭环。
SPECIAL_KEYS = {
    "__missing_member__": ("survey_cbf_jtcy_result", "新增家庭成员"),
    "__head_wrong__": ("survey_cbf_result", "户主信息有误"),
    "__parcel_location__": ("survey_dk_result", "地块位置有误"),
}

#: 证件号类字段：采纳前做校验位 + 同户查重（resolve 阶段）
_IDNO_FIELDS = {"cbfzjhm", "cyzjhm"}

_SURVEY_STATUS_LABELS = {
    "not_surveyed": "未调查",
    "surveyed": "已调查",
    "confirmed": "已确认",
    "skipped": "已跳过",
}


def _mask_id_no(id_no: str | None) -> str:
    if not id_no:
        return ""
    return f"****{id_no[-4:]}"


def _fmt(value) -> str:
    if value is None:
        return ""
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d")
    return str(value)


# 面积换算：库内 scmj/htmj 口径 ㎡（2026-11-04 全系统统一定案），
# 农户门户下发前换算成亩——与前端 utils/areaUnits 的 sqmToMu 同一常数/精度。
_SQM_PER_MU = 666.6666667


def _fmt_mu(value) -> str:
    """㎡ 值 → 亩文案（2 位小数）；空/非数值返回空串（前端显示 —）。"""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return ""
    return f"{num / _SQM_PER_MU:.2f}"


def _license_tenant_code() -> str:
    # 多区域授权约束同县（2026-12-05 方案 B），任取一个授权码的前 6 位即租户码
    authorized_codes = license_validator.get_authorized_region_codes()
    return (authorized_codes[0] if authorized_codes else "")[:6]


# ---------------------------------------------------------------------------
# 找户
# ---------------------------------------------------------------------------


def resolve_by_id_no(db: Session, id_no: str) -> tuple[SurveyCbfResult, str, SurveyCbfJtcyResult | None]:
    """证号 → (户, 视角, 成员行)。户主命中优先；未中再查家庭成员。

    ORM 全局过滤器按 license 授权区域生效，跨县证号查不到（404 语义）。
    """
    row = db.scalar(
        select(SurveyCbfResult)
        .where(SurveyCbfResult.cbfzjhm == id_no)
        .order_by(SurveyCbfResult.id.desc())
        .limit(1)
    )
    if row is not None:
        return row, "head", None

    member = db.scalar(
        select(SurveyCbfJtcyResult)
        .where(SurveyCbfJtcyResult.cyzjhm == id_no)
        .order_by(SurveyCbfJtcyResult.id.desc())
        .limit(1)
    )
    if member is None:
        raise FarmerPortalError(status_code=status.HTTP_401_UNAUTHORIZED, detail="未查到本户信息，请重拍或联系村委")
    household = db.scalar(
        select(SurveyCbfResult)
        .where(SurveyCbfResult.contractor_uid == member.contractor_uid)
        .order_by(SurveyCbfResult.id.desc())
        .limit(1)
    )
    if household is None:
        raise FarmerPortalError(status_code=status.HTTP_401_UNAUTHORIZED, detail="未查到本户信息，请重拍或联系村委")
    return household, "member", member


def build_summary(contractor: SurveyCbfResult, member: SurveyCbfJtcyResult | None) -> dict:
    """确认页摘要：只给最小信息（村组 / 户主姓氏 / 人数），让用户确认"是我的"。"""
    head_name = contractor.cbfmc or ""
    return {
        "groupName": contractor.group_region_name or "",
        "headSurname": head_name[:1] + "**" if head_name else "",
        "memberCount": contractor.cbfcysl or 0,
        "viewerRole": "member" if member is not None else "head",
    }


# ---------------------------------------------------------------------------
# 白名单 DTO（profile）
# ---------------------------------------------------------------------------


def _relation_labels(db: Session) -> dict[str, str]:
    """与户主关系 代码 → 名称（ NYT/T 2539 c20 代码表，缺则原样返回码）。"""
    from app.models.dictionary import DictionaryItem

    rows = db.scalars(
        select(DictionaryItem).where(DictionaryItem.dict_type == "nyt2539_c20_relation_to_head").order_by(DictionaryItem.id)
    ).all()
    return {r.item_value: r.item_name for r in rows}


def build_profile(db: Session, contractor: SurveyCbfResult, member: SurveyCbfJtcyResult | None, viewer_name: str) -> dict:
    members = contractor_repository.list_family_members(db, contractor)
    parcels = _load_parcels(db, contractor)
    contracts = contractor_service._load_contract_infos(db, contractor)
    rel_labels = _relation_labels(db)

    member_view = None
    if member is not None:
        member_view = _mask_id_no(member.cyzjhm)

    return {
        "code": contractor.cbfbm,
        "contractorUid": contractor.contractor_uid,
        "headName": contractor.cbfmc,
        "groupName": contractor.group_region_name or "",
        "address": contractor.cbfdz,
        "surveyStatus": _SURVEY_STATUS_LABELS.get(contractor.survey_status, contractor.survey_status),
        "relationOptions": [{"code": k, "label": v} for k, v in rel_labels.items()],
        "memberCount": contractor.cbfcysl or len(members),
        "viewer": {
            "name": viewer_name,
            "role": "member" if member is not None else "head",
            "idNoMasked": member_view,
        },
        "familyMembers": [
            {
                "memberUid": item.member_uid,
                "name": item.cyxm,
                # 2026-11-28 口径：查本户的是已过身份证验证的本户人，且公示表本就
                # 贴全村——下发完整证号与关系名称，方便农户逐字核对提出纠错
                "relationToHead": rel_labels.get(item.yhzgx or "", item.yhzgx or ""),
                "relationCode": item.yhzgx,
                "idNo": item.cyzjhm or "",
                "isCoOwner": item.sfgyr == "1",
                "isHead": item.cyzjhm == contractor.cbfzjhm,
            }
            for item in members
        ],
        "parcels": parcels,
        "contracts": contracts,
    }


def _load_parcels(db: Session, contractor: SurveyCbfResult) -> list[dict]:
    """地块清单：survey_cbdkxx_result（合同面积 + parcel_uid）× survey_dk_result（实测/四至）。

    走 ORM 而非 land_parcel_repository 的原生 SQL——匿名会话同样吃 ORM 全局
    过滤器（license 区域），且需要 parcel_uid 供纠错定位。
    """
    from app.models.survey import SurveyCbdkxxResult

    cbdkxx_rows = db.scalars(
        select(SurveyCbdkxxResult).where(
            SurveyCbdkxxResult.cbfbm == contractor.cbfbm,
            SurveyCbdkxxResult.result_status.notin_(["removed", "split_source"]),
        )
    ).all()
    if not cbdkxx_rows:
        return []
    htmj_map = {row.dkbm: row.htmj for row in cbdkxx_rows}
    dkbm_list = list(htmj_map.keys())

    dk_rows = db.scalars(
        select(SurveyDkResult).where(
            SurveyDkResult.dkbm.in_(dkbm_list),
            SurveyDkResult.result_status != "removed",
        )
    ).all()

    result = []
    for dk in dk_rows:
        result.append(
            {
                "parcelUid": dk.parcel_uid,
                "dkbm": dk.dkbm,
                "dkmc": dk.dkmc,
                "contractAreaMu": _fmt_mu(htmj_map.get(dk.dkbm)),
                "surveyAreaMu": _fmt_mu(dk.scmj),
                "isJbnt": dk.sfjbnt == "1",
                "east": dk.dkdz,
                "west": dk.dkxz,
                "south": dk.dknz,
                "north": dk.dkbz,
            }
        )
    return result


# ---------------------------------------------------------------------------
# 纠错建议
# ---------------------------------------------------------------------------


def _get_editable_row(db: Session, target_table: str, target_uid: str):
    """按 target_table + uid 取可编辑行；不存在返回 None。"""
    if target_table == "survey_cbf_result":
        return db.scalar(select(SurveyCbfResult).where(SurveyCbfResult.contractor_uid == target_uid).order_by(SurveyCbfResult.id.desc()).limit(1))
    if target_table == "survey_cbf_jtcy_result":
        return db.scalar(select(SurveyCbfJtcyResult).where(SurveyCbfJtcyResult.member_uid == target_uid).order_by(SurveyCbfJtcyResult.id.desc()).limit(1))
    if target_table == "survey_dk_result":
        return db.scalar(select(SurveyDkResult).where(SurveyDkResult.parcel_uid == target_uid).order_by(SurveyDkResult.id.desc()).limit(1))
    return None


def _assert_target_belongs_to_household(db: Session, contractor: SurveyCbfResult, target_table: str, target_uid: str) -> None:
    """⛔ 越权闸：target_uid 必须真实属于令牌对应的这一户。"""
    if target_table == "survey_cbf_result":
        if target_uid != contractor.contractor_uid:
            raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="纠错对象不属于本户")
        return
    if target_table == "survey_cbf_jtcy_result":
        member = db.scalar(
            select(SurveyCbfJtcyResult).where(
                SurveyCbfJtcyResult.member_uid == target_uid,
                SurveyCbfJtcyResult.contractor_uid == contractor.contractor_uid,
            )
        )
        if member is None:
            raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="纠错对象不属于本户")
        return
    if target_table == "survey_dk_result":
        # ⛔ 2026-11-28 修复越权洞：此前只查地块存在，持任一户令牌可纠错任意地块。
        # ⛔ 关联键口径：cbdkxx.parcel_info_uid 与 dk.parcel_uid 是两套 ID（实测匹配 0），
        # 真实链路是 cbdkxx.dkbm = dk.dkbm —— 必须经 dkbm 链校验地块挂在本户 cbfbm 下
        linked = db.scalar(
            select(SurveyCbdkxxResult.id)
            .join(SurveyDkResult, SurveyDkResult.dkbm == SurveyCbdkxxResult.dkbm)
            .where(
                SurveyDkResult.parcel_uid == target_uid,
                SurveyCbdkxxResult.cbfbm == contractor.cbfbm,
            )
            .limit(1)
        )
        if linked is None:
            raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="纠错对象不属于本户")
        return
    raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="纠错对象类型不支持")


def validate_field_key(target_table: str, field_key: str) -> str:
    label = FIELD_WHITELIST.get((target_table, field_key))
    if label is None:
        raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="不支持纠错的字段")
    return label


def read_current_value(db: Session, target_table: str, target_uid: str, field_key: str) -> str | None:
    row = _get_editable_row(db, target_table, target_uid)
    if row is None:
        return None
    return _fmt(getattr(row, field_key, None))


def _family_rows(db: Session, contractor: SurveyCbfResult) -> list[SurveyCbfJtcyResult]:
    return contractor_repository.list_family_members(db, contractor)


def _describe_current_head(contractor: SurveyCbfResult) -> str:
    return "{name}（证号后四位 {masked}）".format(name=contractor.cbfmc or "", masked=_mask_id_no(contractor.cbfzjhm))


def _parse_special_value(field_key: str, new_value: str) -> dict:
    """特殊纠错项的 new_value 必须是 JSON：缺成员 {name,idNo,relation}；户主 {name,idNo}；
    地块位置有误 → EPSG:4326 GeoJSON Polygon（农户在地图上重绘）。"""
    import json as _json

    try:
        parsed = _json.loads(new_value)
    except ValueError:
        raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="提交数据格式错误")
    if not isinstance(parsed, dict):
        raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="提交数据格式错误")
    if field_key == "__parcel_location__":
        if parsed.get("type") != "Polygon":
            raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="重绘的地块位置格式不正确")
        rings = parsed.get("coordinates")
        if not isinstance(rings, list) or not rings or not isinstance(rings[0], list) or len(rings[0]) < 4:
            raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="绘制的地块边界点太少，请重新绘制")
        point_count = sum(len(r) for r in rings if isinstance(r, list))
        if point_count > 1000:
            raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="绘制的边界点过多，请简化后重绘")
        return parsed
    name = str(parsed.get("name") or "").strip()
    id_no = str(parsed.get("idNo") or "").strip().upper()
    if not name or not id_no:
        raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="姓名与证件号码均为必填")
    if not validate_id_no(id_no):
        raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="证件号码校验不通过，请核对后重填")
    if field_key == "__missing_member__" and len(str(parsed.get("relation") or "").strip()) > 20:
        raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="与户主关系填写过长")
    return parsed


def submit_corrections(
    db: Session,
    *,
    contractor: SurveyCbfResult,
    member: SurveyCbfJtcyResult | None,
    items: list[dict],
    evidence_paths: list[str],
    ip: str,
    ua: str,
) -> list[dict]:
    """写入纠错建议。items 已过白名单校验；old_value 服务端读库。"""
    if not items or len(items) > 20:
        raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="纠错字段数量不符合要求")

    seen_keys: set[tuple[str, str, str]] = set()
    rows: list[FarmerCorrection] = []
    for item in items:
        target_table = str(item.get("targetTable") or "")
        target_uid = str(item.get("targetUid") or "")
        field_key = str(item.get("fieldKey") or "")
        new_value = str(item.get("newValue") or "").strip()
        reason = str(item.get("reason") or "").strip() or None
        if not new_value:
            raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="建议值不能为空")

        # ---- 特殊纠错项（缺成员 / 户主有误）：结构性建议，与普通字段纠错分流 ----
        special_table = SPECIAL_KEYS.get(field_key)
        if special_table is not None:
            if target_table != special_table[0]:
                raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="纠错对象不属于本户")
            if field_key == "__parcel_location__":
                # 目标是地块：走 dkbm 归属链校验（与 get_parcel_geometry 同一闸）
                _assert_target_belongs_to_household(db, contractor, target_table, target_uid)
            elif target_uid != contractor.contractor_uid:
                raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="纠错对象不属于本户")
            label = special_table[1]
            _parse_special_value(field_key, new_value)
            if field_key == "__head_wrong__":
                old_value = _describe_current_head(contractor)
            elif field_key == "__parcel_location__":
                old_value = "现有地块边界图形"
            else:
                old_value = f"现有 {len(_family_rows(db, contractor))} 名成员"
        else:
            label = validate_field_key(target_table, field_key)
            _assert_target_belongs_to_household(db, contractor, target_table, target_uid)

            old_value = read_current_value(db, target_table, target_uid, field_key)
            if (target_table, field_key) == ("survey_cbf_jtcy_result", "yhzgx"):
                # 与户主关系是字典码表字段：农户下拉传的是名称，须校验合法
                # 且按名称与当前值比较（库里存的是代码，直接比永远不等）
                rel_labels = _relation_labels(db)
                if new_value not in rel_labels.values():
                    raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="与户主关系请从列表中选择")
                if rel_labels.get(old_value or "", old_value or "") == new_value:
                    raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="建议值与当前值相同")
            if new_value == old_value:
                raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="建议值与当前值相同")
            if field_key in _IDNO_FIELDS and not validate_id_no(new_value):
                raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="建议的证件号码校验不通过，请核对后重填")

        key = (target_table, target_uid, field_key)
        if key in seen_keys:
            raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="同一字段重复提交")
        seen_keys.add(key)

        existing = db.scalar(
            select(FarmerCorrection).where(
                FarmerCorrection.contractor_uid == contractor.contractor_uid,
                FarmerCorrection.target_table == target_table,
                FarmerCorrection.target_uid == target_uid,
                FarmerCorrection.field_key == field_key,
                FarmerCorrection.status == CORRECTION_STATUS_PENDING,
            )
        )
        if existing is not None:
            raise FarmerPortalError(status_code=status.HTTP_409_CONFLICT, detail="该字段已有待处理的纠错建议")

        rows.append(
            FarmerCorrection(
                tenant_code=contractor.tenant_code,
                region_code=contractor.group_region_code or "",
                contractor_uid=contractor.contractor_uid,
                cbfbm=contractor.cbfbm,
                cbfmc=contractor.cbfmc,
                target_table=target_table,
                target_uid=target_uid,
                field_key=field_key,
                field_label=label,
                old_value=old_value,
                new_value=new_value,
                reason=reason,
                evidence_files=evidence_paths if len(items) == 1 else None,
                status=CORRECTION_STATUS_PENDING,
                submitted_ip=ip,
                submitted_ua=ua[:255],
            )
        )

    db.add_all(rows)
    db.commit()
    return [_serialize_correction(row) for row in rows]


def list_my_corrections(db: Session, contractor_uid: str, limit: int = 50) -> list[dict]:
    rows = db.scalars(
        select(FarmerCorrection)
        .where(FarmerCorrection.contractor_uid == contractor_uid)
        .order_by(FarmerCorrection.id.desc())
        .limit(limit)
    ).all()
    return [_serialize_correction(row) for row in rows]


def _serialize_correction(row: FarmerCorrection) -> dict:
    return {
        "id": row.id,
        "targetTable": row.target_table,
        "targetUid": row.target_uid,
        "fieldKey": row.field_key,
        "fieldLabel": row.field_label,
        "oldValue": row.old_value,
        "newValue": row.new_value,
        "appliedValue": row.applied_value,
        "status": row.status,
        "appliedAt": row.applied_at.isoformat() if row.applied_at else None,
        "appliedByName": row.applied_by_name,
        "reviewNote": row.review_note,
        "createdAt": row.created_at.isoformat() if row.created_at else None,
    }


def resolve_corrections(
    db: Session,
    *,
    accept_ids: list[int],
    reject_items: list[dict],
    operator_id: int,
    operator_name: str,
) -> list[dict]:
    """调查员处理纠错建议（登录态，require_permission("contractors.manage")）。

    accept：读当前库值判定——等于建议值/两者皆非 → accepted（applied_value=实际值）；
    等于原值 → 保持 pending（没动过，不算处理）。
    reject：review_note 必填。
    """
    now = datetime.now(UTC)
    updated: list[FarmerCorrection] = []

    for correction_id in accept_ids:
        row = db.get(FarmerCorrection, correction_id)
        if row is None or row.status != CORRECTION_STATUS_PENDING:
            continue
        if row.field_key in SPECIAL_KEYS:
            # 结构性建议（缺成员/户主有误）不由系统回写字段：调查员已在表单里
            # 手工处理，点“已处理”仅闭环留痕，applied_value 记农户建议原文
            row.status = CORRECTION_STATUS_ACCEPTED
            row.applied_by = operator_id
            row.applied_by_name = operator_name
            row.applied_at = now
            row.applied_value = row.new_value
            updated.append(row)
            continue
        current = read_current_value(db, row.target_table, row.target_uid, row.field_key)
        if current is not None and current == (row.old_value or ""):
            continue  # 没动过，保持 pending
        row.status = CORRECTION_STATUS_ACCEPTED
        row.applied_by = operator_id
        row.applied_by_name = operator_name
        row.applied_at = now
        row.applied_value = current
        updated.append(row)

    for item in reject_items:
        row = db.get(FarmerCorrection, int(item.get("id") or 0))
        note = str(item.get("note") or "").strip()
        if row is None or row.status != CORRECTION_STATUS_PENDING:
            continue
        if not note:
            raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="驳回时必须填写原因")
        row.status = CORRECTION_STATUS_REJECTED
        row.applied_by = operator_id
        row.applied_by_name = operator_name
        row.applied_at = now
        row.review_note = note
        updated.append(row)

    db.commit()
    return [_serialize_correction(row) for row in updated]


def list_pending_for_household(db: Session, contractor_uid: str) -> list[dict]:
    rows = db.scalars(
        select(FarmerCorrection)
        .where(
            FarmerCorrection.contractor_uid == contractor_uid,
            FarmerCorrection.status == CORRECTION_STATUS_PENDING,
        )
        .order_by(FarmerCorrection.id.asc())
    ).all()
    return [_serialize_correction(row) for row in rows]


# ---------------------------------------------------------------------------
# 地块图形（农户"看地图"，2026-11-28）
# ---------------------------------------------------------------------------


def get_parcel_geometry(db: Session, contractor: SurveyCbfResult, parcel_uid: str) -> dict:
    """本户地块的 GeoJSON。⛔ 越权闸：必须通过承包地块关系表挂在本户 cbfbm 下。

    geom 列不在 ORM 模型上（GIS 专用），走参数化 SQL 读取，坐标原样返回
    （CGCS2000 投影米制），前端自行 fit 视图，不做重投影。
    """
    # 越权闸：地块必须经 dkbm 链挂在本户 cbfbm 下（parcel_info_uid 与 parcel_uid
    # 是两套 ID，不能互查，实测 0 匹配）
    dk_row = db.scalar(
        select(SurveyDkResult).where(SurveyDkResult.parcel_uid == parcel_uid).order_by(SurveyDkResult.id.desc()).limit(1)
    )
    if dk_row is None:
        raise FarmerPortalError(status_code=status.HTTP_404_NOT_FOUND, detail="该地块不属于本户")
    linked = db.scalar(
        select(SurveyCbdkxxResult.id).where(
            SurveyCbdkxxResult.cbfbm == contractor.cbfbm,
            SurveyCbdkxxResult.dkbm == dk_row.dkbm,
        ).limit(1)
    )
    if linked is None:
        raise FarmerPortalError(status_code=status.HTTP_404_NOT_FOUND, detail="该地块不属于本户")
    row = db.execute(
        text(
            # 4528 是 CGCS2000 38 带投影米制，OL 无内置定义；转 4490（CGCS2000 经纬度）
            # 下发，前端按 EPSG:4326 渲染（厘米级差异，展示无影响）
            "select dkmc, scmj, st_asgeojson(st_transform(geom, 4490)) as gj "
            "from survey_dk_result where parcel_uid = :p "
            "order by id desc limit 1"
        ),
        {"p": parcel_uid},
    ).mappings().first()
    if row is None or row["gj"] is None:
        raise FarmerPortalError(status_code=status.HTTP_404_NOT_FOUND, detail="该地块暂无图形数据")
    import json as _json

    return {
        "dkmc": row["dkmc"],
        "scmj": _fmt(row["scmj"]),
        "geojson": _json.loads(row["gj"]),
    }


# ---------------------------------------------------------------------------
# 证据照片
# ---------------------------------------------------------------------------


def save_evidence_files(tenant_code: str, files: list[tuple[str, bytes]]) -> list[str]:
    """证据照片落 storage/farmer-evidence/<tenant>/。仅 jpg/png，≤5 张。"""
    from app.paths import STORAGE_DIR

    if len(files) > MAX_EVIDENCE_FILES:
        raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="证据照片最多 5 张")
    base_dir = Path(STORAGE_DIR) / "farmer-evidence" / (tenant_code or "unknown")
    base_dir.mkdir(parents=True, exist_ok=True)
    saved: list[str] = []
    for content_type, data in files:
        ext = _EVIDENCE_TYPES.get(content_type)
        if ext is None:
            raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="证据照片仅支持 jpg/png")
        if not data or len(data) > MAX_EVIDENCE_BYTES:
            raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="证据照片大小不符合要求")
        if not (data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n"):
            raise FarmerPortalError(status_code=status.HTTP_400_BAD_REQUEST, detail="证据照片仅支持 jpg/png")
        stored = f"{uuid.uuid4().hex}{ext}"
        (base_dir / stored).write_bytes(data)
        saved.append(f"farmer-evidence/{tenant_code or 'unknown'}/{stored}")
    return saved


# ---------------------------------------------------------------------------
# 审计
# ---------------------------------------------------------------------------


def write_log(
    db: Session,
    *,
    event: str,
    ip: str,
    result: str,
    reason: str | None = None,
    id_no_hash: str | None = None,
    contractor=None,
    ua: str | None = None,
) -> None:
    """访问审计。⛔ 证号只落哈希；region/tenant 尽力取户数据，无户则填授权租户。"""
    tenant = contractor.tenant_code if contractor is not None else _license_tenant_code()
    region = (contractor.group_region_code or "") if contractor is not None else ""
    db.add(
        FarmerPortalLog(
            tenant_code=tenant or "",
            region_code=region,
            event=event,
            ip=ip or "unknown",
            id_no_hash=id_no_hash,
            contractor_uid=contractor.contractor_uid if contractor is not None else None,
            result=result,
            reason=reason,
            ua=(ua or "")[:255],
        )
    )
    db.commit()
