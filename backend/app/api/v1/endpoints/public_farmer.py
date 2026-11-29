# -*- coding: utf-8 -*-
"""农户扫码门户公开接口（免登录）。

⛔ 鉴权口径（docs/farmer_portal_design.md 第二节）：
- ``lookup`` 完全匿名，防线 = 限频 + 输入收敛 + 统一文案 + license 闸；
- ``profile`` / ``corrections`` / ``my-corrections`` 走 ``require_farmer_view_session``；
- license 中间件白名单**不放行** /api/v1/public —— 授权失效则门户整体不可用。
- 所有失败对农户显示同一套文案（防枚举）；内部差异只落 farmer_portal_logs。
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from sqlalchemy import select

from app.api.deps import get_current_user, get_db, require_farmer_view_session, require_permission
from app.core import farmer_access, farmer_throttle
from app.core.license import LicenseStatus, license_validator
from app.models.user import User
from app.schemas.response import ApiResponse
from app.services import farmer_portal_service
from app.services.ocr_service import (
    OcrBusyError,
    OcrFailedError,
    OcrInputError,
    OcrQualityError,
    recognize_id_card,
)

router = APIRouter()

#: 对外统一文案：查无 / 限频 / OCR 失败一律同一句话（防枚举）
_LOOKUP_FAIL_MESSAGE = "未识别到有效信息，请重拍身份证或联系村委"


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@router.post("/lookup", response_model=ApiResponse[dict])
def lookup_by_id_card(
    request: Request,
    image: UploadFile = File(...),
    db=Depends(get_db),
):
    """拍身份证人像面 → OCR 证号 → 找户 → 签 30 分钟受限会话。

    返回 ``{token, expiresIn, summary}``；summary 只有村组 / 户主姓氏 / 人数，
    数据在用户确认"是我的"之后由 profile 提供。
    """
    ip = _client_ip(request)
    ua = request.headers.get("user-agent", "")

    if license_validator.validate().status != LicenseStatus.VALID:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="系统未授权，请联系管理员")

    data = image.file.read()
    content_type = image.content_type
    try:
        ocr = recognize_id_card(data, content_type)
    except OcrInputError:
        # 输入不合法也计失败次数：防止攻击者用垃圾文件绕过失败锁定
        farmer_throttle.record_lookup_failure(ip)
        farmer_portal_service.write_log(db, event="lookup_fail", ip=ip, result="fail", reason="bad_input", ua=ua)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="仅支持 5MB 以内的 jpg/png 图片")
    except OcrQualityError as exc:
        # 拍摄质量问题：给具体指导文案（只描述图像属性，无枚举风险）。
        # 仍计失败次数——真用户重拍几次远到不了连败锁定的阈值，垃圾图过不了输入关。
        farmer_throttle.record_lookup_failure(ip)
        farmer_portal_service.write_log(
            db, event="lookup_fail", ip=ip, result="fail", reason=f"quality:{exc.reason}", ua=ua
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.message)
    except OcrBusyError:
        farmer_portal_service.write_log(db, event="lookup_fail", ip=ip, result="fail", reason="busy", ua=ua)
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=_LOOKUP_FAIL_MESSAGE)
    except OcrFailedError:
        farmer_throttle.record_lookup_failure(ip)
        farmer_portal_service.write_log(
            db, event="lookup_fail", ip=ip, result="fail", reason="ocr_failed", ua=ua
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=_LOOKUP_FAIL_MESSAGE)

    allowed, reason = farmer_throttle.check_lookup_allowed(ip, farmer_access.hash_id_no(ocr.id_no))
    if not allowed:
        farmer_portal_service.write_log(
            db, event="lookup_fail", ip=ip, result="fail", reason=reason, id_no_hash=farmer_access.hash_id_no(ocr.id_no), ua=ua
        )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=_LOOKUP_FAIL_MESSAGE)

    try:
        contractor, role, member = farmer_portal_service.resolve_by_id_no(db, ocr.id_no)
    except farmer_portal_service.FarmerPortalError:
        farmer_throttle.record_lookup_failure(ip)
        farmer_portal_service.write_log(
            db, event="lookup_fail", ip=ip, result="fail", reason="not_found", id_no_hash=farmer_access.hash_id_no(ocr.id_no), ua=ua
        )
        # 2026-11-28 口径调整：识别成功但查无此户时给"友好提示"——告知识别到谁
        # + 未查询到本户。持证人本来就知道自己是谁，回显姓名无泄漏；DB 侧只暴露
        # "这一户不存在"，而枚举必须逐张传图（限频 20/天/IP），攻击面不变。
        if ocr.name:
            masked = ocr.name[0] + "*" * max(len(ocr.name) - 1, 1)
            detail = f"已识别到「{masked}」的证件，但系统中未查询到该户信息。请确认本户是否属于已入库的村组，或联系村委会核实"
        else:
            detail = "证件识别成功，但系统中未查询到该户信息。请确认本户是否属于已入库的村组，或联系村委会核实"
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail)

    farmer_throttle.record_lookup_success(ip)
    token, minutes = farmer_access.create_farmer_token(
        contractor_uid=contractor.contractor_uid,
        cbfbm=contractor.cbfbm,
        viewer_name=ocr.name or "",
        via="ocr",
        role=role,
        member_uid=member.member_uid if member is not None else None,
    )
    farmer_portal_service.write_log(
        db,
        event="lookup_ok",
        ip=ip,
        result="ok",
        reason=None,
        id_no_hash=farmer_access.hash_id_no(ocr.id_no),
        contractor=contractor,
        ua=ua,
    )
    return {
        "data": {
            "token": token,
            "expiresIn": minutes * 60,
            "viewerName": ocr.name or "",
            "summary": farmer_portal_service.build_summary(contractor, member),
        }
    }


@router.get("/profile", response_model=ApiResponse[dict])
def get_profile(
    db=Depends(get_db),
    session: dict = Depends(require_farmer_view_session),
):
    """本户白名单视图。⛔ 不接受任何查询参数定位户——只认令牌 sub。"""
    contractor = farmer_portal_service._get_editable_row(db, "survey_cbf_result", session["sub"])
    if contractor is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="会话已失效，请重新拍摄身份证")
    member = None
    if session.get("role") == "member" and session.get("mid"):
        member = db.scalar(
            select(farmer_portal_service.SurveyCbfJtcyResult).where(
                farmer_portal_service.SurveyCbfJtcyResult.member_uid == session["mid"],
                farmer_portal_service.SurveyCbfJtcyResult.contractor_uid == contractor.contractor_uid,
            )
        )
    data = farmer_portal_service.build_profile(db, contractor, member, session.get("nm") or "")
    return {"data": data}


@router.post("/corrections", response_model=ApiResponse[list])
def submit_corrections(
    request: Request,
    payload: str = Form(..., description="纠错项 JSON 数组"),
    files: list[UploadFile] = File(default=[]),
    db=Depends(get_db),
    session: dict = Depends(require_farmer_view_session),
):
    """提交字段级纠错建议。证据照片可选（≤5 张 jpg/png）。"""
    ip = _client_ip(request)
    ua = request.headers.get("user-agent", "")
    contractor = farmer_portal_service._get_editable_row(db, "survey_cbf_result", session["sub"])
    if contractor is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="会话已失效，请重新拍摄身份证")

    try:
        items = json.loads(payload)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请求体格式错误")
    if not isinstance(items, list):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请求体格式错误")

    evidence_paths: list[str] = []
    if files:
        raw_files = []
        for f in files[: farmer_portal_service.MAX_EVIDENCE_FILES + 1]:
            raw_files.append((f.content_type, f.file.read()))
        evidence_paths = farmer_portal_service.save_evidence_files(contractor.tenant_code, raw_files)

    try:
        rows = farmer_portal_service.submit_corrections(
            db,
            contractor=contractor,
            member=None,
            items=items,
            evidence_paths=evidence_paths,
            ip=ip,
            ua=ua,
        )
    except farmer_portal_service.FarmerPortalError as exc:
        farmer_portal_service.write_log(
            db, event="correction_submit", ip=ip, result="fail",
            reason=f"reject:{exc.detail}"[:120], contractor=contractor, ua=ua,
        )
        raise
    farmer_portal_service.write_log(
        db, event="correction_submit", ip=ip, result="ok", reason=None, contractor=contractor, ua=ua
    )
    return {"data": rows}


@router.get("/parcel-geom", response_model=ApiResponse[dict])
def parcel_geometry(
    parcelUid: str,
    db=Depends(get_db),
    session: dict = Depends(require_farmer_view_session),
):
    """本户地块图形（GeoJSON，CGCS2000 投影坐标）。⛔ 只认令牌那一户的地块。"""
    contractor = farmer_portal_service._get_editable_row(db, "survey_cbf_result", session["sub"])
    if contractor is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="会话已失效，请重新拍摄身份证")
    data = farmer_portal_service.get_parcel_geometry(db, contractor, parcelUid)
    return {"data": data}


@router.get("/my-corrections", response_model=ApiResponse[list])
def my_corrections(
    db=Depends(get_db),
    session: dict = Depends(require_farmer_view_session),
):
    """农户回音：本户最近 5 条纠错的处理结果（含驳回原因）。"""
    rows = farmer_portal_service.list_my_corrections(db, session["sub"])
    return {"data": rows}


# ---------------------------------------------------------------------------
# 登录态：调查员处理纠错（判定 + 列表）
# 挂 admin_router（前缀 /farmer-corrections）——语义上不属于"公开"前缀，
# 走登录态 + 权限位，license 中间件照常拦截。
# ---------------------------------------------------------------------------

admin_router = APIRouter()


@admin_router.get("", response_model=ApiResponse[list])
def pending_for_household(
    contractorUid: str,
    db=Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """调查端：某户待处理的纠错建议（弹窗批注数据源）。"""
    from app.services.data_access_service import data_access_service

    contractor = farmer_portal_service._get_editable_row(db, "survey_cbf_result", contractorUid)
    if contractor is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="承包方不存在")
    data_access_service.ensure_code_in_scope(current_user, contractor.cbfbm, detail="承包方不在当前数据权限范围内")
    return {"data": farmer_portal_service.list_pending_for_household(db, contractorUid)}


@admin_router.post("/resolve", response_model=ApiResponse[list])
def resolve_corrections(
    request_body: dict,
    db=Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """调查员处理纠错：acceptIds / rejectItems[{id, note}]（判定规则见设计文档第六节）。"""
    rows = farmer_portal_service.resolve_corrections(
        db,
        accept_ids=[int(x) for x in request_body.get("acceptIds") or []],
        reject_items=request_body.get("rejectItems") or [],
        operator_id=current_user.id,
        operator_name=current_user.real_name or current_user.username,
    )
    return {"data": rows}
