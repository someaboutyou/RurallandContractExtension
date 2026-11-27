from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db, require_permission
from app.models.fbf import Fbf
from app.models.user import User
from app.schemas.issuer import (
    IssuerAnnouncementRequest,
    IssuerBundleExportRequest,
    IssuerContractorRead,
    IssuerCreate,
    IssuerDocxExportRequest,
    IssuerExportJobRequest,
    IssuerMergeRequest,
    IssuerRead,
    IssuerUpdate,
)
from app.schemas.land_parcel import LandParcelItem
from app.schemas.pagination import PageResponse
from app.schemas.response import ApiResponse
from app.services.data_access_service import data_access_service
from app.services.issuer_excel_transfer import issuer_excel_transfer_service
from app.services.issuer_service import issuer_service
from app.services.land_parcel_service import land_parcel_service

router = APIRouter()


@router.get("", response_model=ApiResponse[PageResponse[IssuerRead]])
def list_issuers(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    keyword: str | None = Query(default=None),
    region_code: str | None = Query(default=None, alias="regionCode"),
    batch_id: int | None = Query(default=None, alias="batchId"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("issuers.view")),
):
    return {
        "data": issuer_service.list_issuers(
            db,
            page=page,
            page_size=page_size,
            current_user=current_user,
            keyword=keyword,
            region_code=region_code,
            batch_id=batch_id,
        )
    }


@router.post("", response_model=ApiResponse[IssuerRead], status_code=status.HTTP_201_CREATED)
def create_issuer(
    payload: IssuerCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("issuers.manage")),
):
    return {"data": issuer_service.create_issuer(db, payload.model_dump(), current_user)}


@router.post("/merge", response_model=ApiResponse[dict])
def merge_issuers(
    payload: IssuerMergeRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("issuers.manage")),
):
    """合并发包方：选中多条记录，指定一条保留，其余划转后删除。"""
    return {
        "data": issuer_service.merge_issuers(
            db, payload.keepCode, payload.mergeCodes, current_user
        )
    }


# ── 发包方调查表 Excel 导入 / 导出 ──────────────────────────────────────────


@router.get("/xls")
def export_issuers_xls(
    keyword: str | None = Query(default=None),
    batch_id: int | None = Query(default=None, alias="batchId"),
    region_code: str | None = Query(default=None, alias="regionCode"),
    codes: str | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("issuers.view")),
):
    """导出发包方清单（Excel，口径与页面查询一致）。

    ``codes``（数据中心已选口径，逗号分隔编码）优先；其次 ``batchId``
    （建库中心批次口径）与 ``regionCode``（数据中心区域口径）；都不传即
    数据权限范围内的整库。
    """
    from urllib.parse import quote

    selected_codes = [c.strip() for c in (codes or "").split(",") if c.strip()] or None
    batch_codes = (
        issuer_service.batch_issuer_codes(db, batch_id)
        if batch_id is not None and selected_codes is None
        else None
    )
    filename, content = issuer_excel_transfer_service.export_xls(
        db,
        current_user,
        keyword=keyword if selected_codes is None else None,
        batch_codes=batch_codes,
        region_code=region_code if selected_codes is None else None,
        selected_codes=selected_codes,
    )
    return Response(
        content=content,
        media_type="application/vnd.ms-excel",
        headers={
            "Content-Disposition": f"attachment; filename=\"issuer_survey.xls\"; filename*=UTF-8''{quote(filename)}",
        },
    )


@router.post("/xls/preview")
async def preview_issuers_xls(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("issuers.manage")),
):
    """预览发包方 Excel 导入内容（不入库）。"""
    content = await file.read()
    return {
        "data": issuer_excel_transfer_service.preview_xls(db, current_user, content)
    }


@router.post("/xls/import")
async def import_issuers_xls(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("issuers.manage")),
):
    """导入发包方 Excel 数据。"""
    content = await file.read()
    return {
        "data": issuer_excel_transfer_service.import_xls(db, current_user, content)
    }


# ── 发包方调查表 Word 导出 ──────────────────────────────────────────────────


def _ensure_issuer_exportable(db: Session, issuer_code: str, current_user: User) -> Fbf:
    issuer = db.get(Fbf, issuer_code)
    if issuer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"发包方不存在：{issuer_code}",
        )
    data_access_service.ensure_code_in_scope(
        current_user, issuer.fbfbm, detail="发包方不在当前数据权限范围内"
    )
    return issuer


@router.post("/publicity-xls")
def export_publicity_xls(
    payload: IssuerDocxExportRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("issuers.view")),
):
    """按选中的发包方（村组）导出《调查信息公示签字表》Excel（一个发包方一个 sheet）。"""
    from urllib.parse import quote

    from app.services.village_publicity_export_service import (
        village_publicity_export_service,
    )

    codes: list[str] = []
    seen: set[str] = set()
    for raw_code in payload.codes:
        code = str(raw_code or "").strip()
        if not code or code in seen:
            continue
        seen.add(code)
        issuer = db.get(Fbf, code)
        if issuer is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"发包方不存在：{code}"
            )
        data_access_service.ensure_code_in_scope(
            current_user, issuer.fbfbm, detail="发包方不在当前数据权限范围内"
        )
        codes.append(code)
    if not codes:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="未找到可导出的发包方"
        )

    content, filename = village_publicity_export_service.export(db, codes)
    return Response(
        content=content,
        media_type="application/vnd.ms-excel",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


# ── 村组公示公告（村组公告表） ──────────────────────────────────────────────


@router.get("/{code}/announcement-defaults", response_model=ApiResponse[dict])
def get_announcement_defaults(
    code: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("issuers.view")),
):
    """村组公告表导出对话框默认值（公告日期/截止日期/盖章单位/地址）。"""
    from app.services.village_announcement_export_service import (
        village_announcement_export_service,
    )

    _ensure_issuer_exportable(db, code, current_user)
    return {"data": village_announcement_export_service.defaults(db, code)}


@router.post("/{code}/announcement")
def export_village_announcement(
    code: str,
    payload: IssuerAnnouncementRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("issuers.view")),
):
    """导出单个发包方的《村组公示公告》Word（对齐 CS 版公示公告信息设置）。"""
    from urllib.parse import quote

    from app.services.village_announcement_export_service import (
        DOCX_MEDIA_TYPE,
        village_announcement_export_service,
    )

    _ensure_issuer_exportable(db, code, current_user)
    if payload.endDate < payload.announceDate:
        raise HTTPException(status_code=400, detail="截止日期不能小于公告日期")
    filename, content = village_announcement_export_service.export(
        db,
        code,
        payload.announceDate,
        payload.endDate,
        payload.stampUnit,
        payload.address,
    )
    return Response(
        content=content,
        media_type=DOCX_MEDIA_TYPE,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.post("/export-docx")
def export_issuers_survey_docx(
    payload: IssuerDocxExportRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("issuers.view")),
):
    """按选中的发包方批量导出《发包方调查表》Word（单个 docx / 多个 zip）。"""
    import io
    import zipfile
    from urllib.parse import quote

    from app.services.issuer_survey_docx_service import (
        DOCX_MEDIA_TYPE,
        issuer_survey_docx_service,
    )

    codes: list[str] = []
    seen: set[str] = set()
    for raw_code in payload.codes:
        code = str(raw_code or "").strip()
        if not code or code in seen:
            continue
        seen.add(code)
        codes.append(code)

    files: list[tuple[str, bytes]] = []
    for code in codes:
        _ensure_issuer_exportable(db, code, current_user)
        content, filename = issuer_survey_docx_service.render(db, fbfbm=code)
        files.append((filename, content))

    if not files:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="未找到可导出的发包方调查表"
        )

    if len(files) == 1:
        filename, content = files[0]
        return Response(
            content=content,
            media_type=DOCX_MEDIA_TYPE,
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"
            },
        )

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for filename, content in files:
            archive.writestr(filename, content)
    zip_name = "发包方调查表.zip"
    return Response(
        content=buffer.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(zip_name)}"
        },
    )


# ── 批量导出后台任务（创建 → 轮询进度 → 下载） ─────────────────────────────
# 注意：本组路由必须排在 "/{issuer_code}" 系列之前，否则会被路径参数吞掉。


def _media_type_for(filename: str) -> str:
    if filename.lower().endswith(".zip"):
        return "application/zip"
    if filename.lower().endswith(".docx"):
        from app.services.issuer_survey_docx_service import DOCX_MEDIA_TYPE

        return DOCX_MEDIA_TYPE
    return "application/vnd.ms-excel"


@router.post("/export-jobs", response_model=ApiResponse[dict])
def create_issuer_export_job(
    payload: IssuerExportJobRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("issuers.view")),
):
    """创建发包方批量导出后台任务，立即返回 ``taskId`` 供前端轮询进度。

    kind：``survey`` = 发包方调查表（Word，多个 zip）；``publicity`` = 村组公示签字表
    （一个发包方一个 sheet，合并为一个 xls）。
    导出范围：``codes``（勾选清单）或 ``batchId``（当前批次全部，仍按数据权限收敛）。
    """
    from sqlalchemy import select

    from app.services.issuer_export_task_service import issuer_export_task_service

    # 数据范围在创建任务时一次性校验（端点会话里有 current_user），
    # 后台线程只渲染已通过校验的编码清单。
    codes: list[str] = []
    seen: set[str] = set()
    if payload.codes:
        for raw_code in payload.codes:
            code = str(raw_code or "").strip()
            if not code or code in seen:
                continue
            seen.add(code)
            _ensure_issuer_exportable(db, code, current_user)
            codes.append(code)
    elif payload.batchId is not None:
        # 未勾选时导出当前批次全部：批次快照 ∩ 当前用户数据权限范围。
        batch_codes = issuer_service.batch_issuer_codes(db, payload.batchId)
        scope_filters = data_access_service.build_code_scope_filters(Fbf.fbfbm, current_user)
        scoped = set(
            db.scalars(
                select(Fbf.fbfbm).where(Fbf.fbfbm.in_(batch_codes), *scope_filters)
            ).all()
        )
        codes = [code for code in batch_codes if code in scoped]
    if not codes:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到可导出的发包方")

    try:
        task_id = issuer_export_task_service.create_task(
            kind=payload.kind, codes=codes, user_id=current_user.id
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {"data": {"taskId": task_id}}


@router.post("/export-bundle-jobs", response_model=ApiResponse[dict])
def create_issuer_bundle_export_job(
    payload: IssuerBundleExportRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("issuers.view")),
):
    """合并导出后台任务：按勾选发包方一次性生成所选材料（清单/调查表/公示表/公告表）。"""
    from app.services.issuer_export_task_service import issuer_export_task_service

    codes: list[str] = []
    seen: set[str] = set()
    for raw_code in payload.codes:
        code = str(raw_code or "").strip()
        if not code or code in seen:
            continue
        seen.add(code)
        _ensure_issuer_exportable(db, code, current_user)
        codes.append(code)
    if not codes:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到可导出的发包方")

    announcement = None
    if "announcement" in payload.items:
        if not (
            payload.announceDate
            and payload.endDate
            and payload.stampUnit
            and payload.address
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="请设置村组公告表的公告日期、截止日期、盖章单位和地址",
            )
        if payload.endDate < payload.announceDate:
            raise HTTPException(status_code=400, detail="截止日期不能小于公告日期")
        announcement = {
            "announceDate": payload.announceDate,
            "endDate": payload.endDate,
            "stampUnit": payload.stampUnit,
            "address": payload.address,
        }

    try:
        task_id = issuer_export_task_service.create_bundle_task(
            items=payload.items,
            codes=codes,
            announcement=announcement,
            user_id=current_user.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {"data": {"taskId": task_id}}


@router.get("/export-jobs/{task_id}", response_model=ApiResponse[dict])
def get_issuer_export_job_progress(
    task_id: str,
    current_user: User = Depends(require_permission("issuers.view")),
):
    """查询发包方导出任务进度。"""
    from app.services.issuer_export_task_service import issuer_export_task_service

    try:
        progress = issuer_export_task_service.get_progress(task_id, current_user)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if progress is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="导出任务不存在")
    return {"data": progress}


@router.get("/export-jobs/{task_id}/download")
def download_issuer_export_job(
    task_id: str,
    current_user: User = Depends(require_permission("issuers.view")),
):
    """下载发包方导出成果包。"""
    from urllib.parse import quote

    from app.services.issuer_export_task_service import issuer_export_task_service

    try:
        archive = issuer_export_task_service.get_archive(task_id, current_user)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if archive is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="导出任务不存在或尚未完成"
        )
    filename, payload = archive
    return Response(
        content=payload,
        media_type=_media_type_for(filename),
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.get("/{issuer_code}/survey-docx")
def export_issuer_survey_docx(
    issuer_code: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("issuers.view")),
):
    """导出一个发包方的《发包方调查表》Word。"""
    from urllib.parse import quote

    from app.services.issuer_survey_docx_service import (
        DOCX_MEDIA_TYPE,
        issuer_survey_docx_service,
    )

    issuer = _ensure_issuer_exportable(db, issuer_code, current_user)
    content, filename = issuer_survey_docx_service.render(db, fbfbm=issuer.fbfbm)
    return Response(
        content=content,
        media_type=DOCX_MEDIA_TYPE,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"
        },
    )


@router.put("/{issuer_code}", response_model=ApiResponse[IssuerRead])
def update_issuer(
    issuer_code: str,
    payload: IssuerUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("issuers.manage")),
):
    """更新发包方信息。"""
    return {"data": issuer_service.update_issuer(db, issuer_code, payload.model_dump(), current_user)}


@router.get("/{issuer_code}/contractors", response_model=ApiResponse[list[IssuerContractorRead]])
def list_issuer_contractors(
    issuer_code: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("issuers.view")),
):
    """查询某发包方下辖承包方列表。"""
    return {"data": issuer_service.list_contractors(db, issuer_code, current_user)}


@router.get("/{issuer_code}/parcels", response_model=ApiResponse[list[LandParcelItem]])
def list_issuer_parcels(
    issuer_code: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("issuers.view")),
):
    """查询某发包方下辖承包地块列表。"""
    return {"data": land_parcel_service.get_parcels_for_issuer(db, issuer_code, current_user)}


@router.delete("/{issuer_code}", status_code=status.HTTP_204_NO_CONTENT)
def delete_issuer(
    issuer_code: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("issuers.manage")),
):
    """删除发包方。"""
    issuer_service.delete_issuer(db, issuer_code, current_user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
