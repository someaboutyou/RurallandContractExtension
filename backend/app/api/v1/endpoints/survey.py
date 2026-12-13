import base64
import io
import logging
import os
import subprocess
import tempfile
import zipfile
from pathlib import Path
from datetime import date, datetime, timezone
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select as sa_select
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_permission
from app.models.cbht import CONTRACT_SOURCE_GENERATED, CONTRACT_STATUS_ACTIVE, Cbht
from app.models.survey import SurveyCbdkxxBase, SurveyCbdkxxResult, SurveyCbfResult
from app.models.user import User
from app.schemas.pagination import PageResponse
from app.schemas.response import ApiResponse
from app.schemas.land_parcel import LandParcelItem
from app.schemas.survey import (
    SurveyBatchCreate,
    SurveyBatchRead,
    SurveyAuthorizationCreate,
    SurveyAuthorizationRevoke,
    SurveyChangeDiffRead,
    SurveyChangeHeadRequest,
    SurveyChangeRecordRead,
    SurveyContractorCreate,
    SurveyDeregisteredContractorRead,
    SurveyContractorRead,
    SurveyContractorUpdate,
    SurveyContractRead,
    SurveyContractGenerate,
    SurveyContractPrint,
    SurveyIssuerCreate,
    SurveyIssuerMergeRequest,
    SurveyIssuerMergeResult,
    SurveyIssuerRead,
    SurveyIssuerRowRead,
    SurveyIssuerUpdate,
    SurveyMaintainMembersRequest,
    SurveyDeregisterRequest,
    SurveyAddParcelRequest,
    SurveyRemoveParcelRequest,
    SurveyAttachParcelsRequest,
    SurveyRollbackSwapParcelsRequest,
    SurveyRollbackTransferParcelsRequest,
    SurveySplitParcelRequest,
    SurveySplitParcelPreviewRead,
    SurveySwapParcelsRequest,
    SurveyTransferParcelsRequest,
    SurveySplitHouseholdRequest,
    SurveyMergeHouseholdRequest,
    SurveyCurrentBatchUpdate,
    SurveyBatchSplitRequest,
    ContractorBatchMaintainRequest,
    ContractorDocumentExportRequest,
    ContractorLockRequest,
    ContractorRelationReplaceRequest,
    BatchFormsExportRequest,
    IssuerSurveyDocxExportRequest,
    ParcelSurveyExportRequest,
    SurveyGenerateRequest,
    SurveyPlotSketchMapRead,
    SurveyRestructureCreate,
    SurveyTagCreate,
    SurveyTagDisable,
    SurveyTaskSkip,
    SurveyTaskAssignRequest,
    SurveyTaskRead,
    SurveyParcelGeometryValidateRead,
    SurveyParcelGeometryValidateRequest,
    SurveyParcelBoundaryRead,
    SurveyParcelBoundaryUpdate,
    SurveyParcelAreaCalculateRequest,
    SurveyParcelAreaTruncateRequest,
    SurveyParcelBasicFarmlandRequest,
    SurveyParcelBoundaryInitializeRequest,
    SurveyParcelCodeBoundaryRequest,
    SurveyParcelImageNumberRequest,
    SurveyParcelInitializeRequest,
    SurveyParcelSurveyInfoRequest,
    SurveyPendingOperation,
    SurveyQualityCheckStart,
    ParcelVectorExportRequest,
)
from app.services.contract_template_service import contract_template_service
from app.services.dictionary_service import (
    DEFAULT_SURVEY_ORG,
    SURVEY_ORG_DICT_TYPE,
    dictionary_service,
)
from app.services.land_parcel_service import land_parcel_service
from app.services.survey_service import survey_service

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/batches", response_model=ApiResponse[PageResponse[SurveyBatchRead]])
def list_survey_batches(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    keyword: str | None = Query(default=None),
    batch_status: str | None = Query(default=None, alias="status"),
    region_code: str | None = Query(default=None, alias="regionCode"),
    assignee_id: int | None = Query(default=None, alias="assigneeId", description="只看分派给该调查员的批次"),
    mine_only: bool = Query(
        default=False,
        alias="mineOnly",
        description="只看与我相关的批次（我创建 / 有户分给我）",
    ),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """列出调查批次（名称、状态、进度）。"""
    return {
        "data": survey_service.list_batches(
            db,
            page,
            page_size,
            keyword,
            batch_status,
            region_code,
            current_user,
            assignee_id=assignee_id,
            mine_only=mine_only,
        )
    }


@router.get("/active-batches", response_model=ApiResponse[list[dict]])
def list_active_survey_batches(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """进行中的调查批次（含区域与创建人），供新建批次时把已初始化区域置灰不可选。"""
    return {"data": survey_service.list_active_regions(db, current_user)}


@router.get("/current-batch", response_model=ApiResponse[SurveyBatchRead | None])
def get_current_survey_batch(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """当前用户「进入任务」时记住的批次（未进入过返回 null）。"""
    return {"data": survey_service.get_current_batch(db, current_user)}


@router.put("/current-batch", response_model=ApiResponse[SurveyBatchRead])
def set_current_survey_batch(
    payload: SurveyCurrentBatchUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """记录当前批次，下次进入系统时相关页面默认显示该批次。"""
    return {"data": survey_service.set_current_batch(db, payload.batchId, current_user)}


@router.get("/batches/{batch_id}/stats", response_model=ApiResponse[dict])
def get_survey_batch_stats(
    batch_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """本批次统计：发包方 / 承包方 / 家庭成员 / 承包地块 / 承包合同。"""
    return {"data": survey_service.batch_stats(db, batch_id, current_user)}


@router.post("/batches", response_model=ApiResponse[SurveyBatchRead])
def create_survey_batch(
    payload: SurveyBatchCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """创建调查批次并初始化区域。"""
    return {"data": survey_service.create_batch(db, payload.model_dump(), current_user)}


@router.get("/batches/{batch_id}/tasks", response_model=ApiResponse[PageResponse[SurveyTaskRead]])
def list_survey_tasks(
    batch_id: int,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    keyword: str | None = Query(default=None),
    task_status: str | None = Query(default=None, alias="taskStatus"),
    survey_progress: str | None = Query(
        default=None,
        alias="surveyProgress",
        description="按调查进度过滤：not_started=只看未调查，surveyed=只看已调查（含已确认）",
    ),
    region_code: str | None = Query(default=None, alias="regionCode"),
    mine: bool = Query(default=False, description="只看分配给当前用户的任务"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """分页查询批次内承包方调查任务列表。

    响应额外携带 ``surveySummary``（批次内未调查 / 已调查户数，按当前数据权限口径），
    供承包方管理页在列表上方展示「只看未调查」开关旁的计数。
    """
    return {
        "data": survey_service.list_tasks(
            db,
            batch_id=batch_id,
            page=page,
            page_size=page_size,
            keyword=keyword,
            task_status=task_status,
            survey_progress=survey_progress,
            region_code=region_code,
            current_user=current_user,
            mine=mine,
        )
    }


@router.put("/batches/{batch_id}/tasks/assign", response_model=ApiResponse[dict])
def assign_survey_tasks(
    batch_id: int,
    payload: SurveyTaskAssignRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """批量分配 / 改派承包方调查任务；assigneeId 传 null 表示收回分配。"""
    return {"data": survey_service.assign_tasks(db, batch_id, payload.model_dump(), current_user)}


@router.get("/batches/{batch_id}/assignable-users", response_model=ApiResponse[list[dict]])
def list_survey_assignable_users(
    batch_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """可被分配任务的调查员（同区县、在职），供分配对话框选题。"""
    return {"data": survey_service.list_assignable_users(db, batch_id, current_user)}


@router.get("/assignees", response_model=ApiResponse[list[dict]])
def list_survey_assignees(
    region_code: str | None = Query(default=None, alias="regionCode"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """可指派为调查员的用户（不绑定批次）。

    供两处使用：① 批次列表的「按调查员筛选」下拉；② 新建批次时的「指派调查员」。
    传 ``regionCode`` 时会顺带返回 ``coversRegion``，前端可把管辖范围不含该区域的人置灰。
    """
    return {"data": survey_service.list_assignees(db, current_user, region_code=region_code)}


@router.get(
    "/batches/{batch_id}/tasks/{contractor_uid}/merge-candidates",
    response_model=ApiResponse[list[SurveyTaskRead]],
)
def list_survey_merge_candidates(
    batch_id: int,
    contractor_uid: str,
    keyword: str | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """合户候选承包方：同批次、同村组、状态可参与合户。"""
    return {
        "data": survey_service.list_contractor_candidates(
            db,
            batch_id=batch_id,
            contractor_uid=contractor_uid,
            keyword=keyword,
            purpose="merge",
            current_user=current_user,
        )
    }


@router.get(
    "/batches/{batch_id}/tasks/{contractor_uid}/swap-candidates",
    response_model=ApiResponse[list[SurveyTaskRead]],
)
def list_survey_swap_candidates(
    batch_id: int,
    contractor_uid: str,
    keyword: str | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """地块互换候选承包方：同批次、同村组、未注销且还有可互换地块。"""
    return {
        "data": survey_service.list_contractor_candidates(
            db,
            batch_id=batch_id,
            contractor_uid=contractor_uid,
            keyword=keyword,
            purpose="swap",
            current_user=current_user,
        )
    }


@router.get(
    "/batches/{batch_id}/contractor-codes",
    response_model=ApiResponse[list[str]],
)
def list_survey_contractor_codes(
    batch_id: int,
    prefix: str | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """已占用的承包方编码（可加前缀过滤），供前端生成新编码时去重。"""
    return {
        "data": survey_service.list_contractor_codes(
            db,
            batch_id=batch_id,
            prefix=prefix,
            current_user=current_user,
        )
    }


@router.get("/batches/{batch_id}/deregistered-contractors", response_model=ApiResponse[PageResponse[SurveyDeregisteredContractorRead]])
def list_deregistered_contractors(
    batch_id: int,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    keyword: str | None = Query(default=None),
    region_code: str | None = Query(default=None, alias="regionCode"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """查询批次内已注销承包方列表。"""
    return {
        "data": survey_service.list_deregistered_contractors(
            db,
            batch_id=batch_id,
            page=page,
            page_size=page_size,
            keyword=keyword,
            region_code=region_code,
            current_user=current_user,
        )
    }


@router.post("/batches/{batch_id}/tasks", response_model=ApiResponse[SurveyTaskRead], status_code=status.HTTP_201_CREATED)
def create_survey_contractor(
    batch_id: int,
    payload: SurveyContractorCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """在批次内新增承包方（户）。"""
    return {"data": survey_service.create_contractor(db, batch_id, payload.model_dump(), current_user)}


@router.get("/batches/{batch_id}/issuers", response_model=ApiResponse[PageResponse[SurveyIssuerRowRead]])
def list_survey_issuers(
    batch_id: int,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=200),
    keyword: str | None = Query(default=None),
    region_code: str | None = Query(default=None, alias="regionCode"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """查询批次内发包方列表。"""
    return {
        "data": survey_service.list_issuers(
            db,
            batch_id=batch_id,
            page=page,
            page_size=page_size,
            keyword=keyword,
            region_code=region_code,
            current_user=current_user,
        )
    }


@router.post("/batches/{batch_id}/issuers", response_model=ApiResponse[SurveyIssuerRowRead], status_code=status.HTTP_201_CREATED)
def create_survey_issuer(
    batch_id: int,
    payload: SurveyIssuerCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """在批次内新增发包方。"""
    return {"data": survey_service.create_issuer(db, batch_id, payload.model_dump(), current_user)}


@router.post("/batches/{batch_id}/issuers/merge", response_model=ApiResponse[SurveyIssuerMergeResult])
def merge_survey_issuers(
    batch_id: int,
    payload: SurveyIssuerMergeRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """合并批次内发包方。"""
    return {"data": survey_service.merge_issuers(db, batch_id, payload.model_dump(), current_user)}


@router.post("/batches/{batch_id}/issuers/export-docx")
def export_issuers_survey_docx(
    batch_id: int,
    payload: IssuerSurveyDocxExportRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """按选中的发包方批量导出《发包方调查表》Word（单个 docx / 多个 zip）。"""
    from app.services.issuer_survey_docx_service import (
        DOCX_MEDIA_TYPE,
        issuer_survey_docx_service,
    )

    files: list[tuple[str, bytes]] = []
    seen: set[str] = set()
    for raw_uid in payload.issuerUids:
        issuer_uid = str(raw_uid or "").strip()
        if not issuer_uid or issuer_uid in seen:
            continue
        seen.add(issuer_uid)
        issuer = survey_service.get_issuer(db, batch_id, issuer_uid, current_user)
        content, filename = issuer_survey_docx_service.render(
            db, fbfbm=issuer["code"], batch_id=batch_id
        )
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


@router.get("/batches/{batch_id}/issuers/{issuer_uid}/survey-docx")
def export_issuer_survey_docx(
    batch_id: int,
    issuer_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """导出一个发包方的《发包方调查表》Word。"""
    from app.services.issuer_survey_docx_service import (
        DOCX_MEDIA_TYPE,
        issuer_survey_docx_service,
    )

    issuer = survey_service.get_issuer(db, batch_id, issuer_uid, current_user)
    content, filename = issuer_survey_docx_service.render(
        db, fbfbm=issuer["code"], batch_id=batch_id
    )
    return Response(
        content=content,
        media_type=DOCX_MEDIA_TYPE,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"
        },
    )


@router.get("/batches/{batch_id}/issuers/{issuer_uid}", response_model=ApiResponse[SurveyIssuerRead])
def get_survey_issuer(
    batch_id: int,
    issuer_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """查询批次内单个发包方详情。"""
    return {"data": survey_service.get_issuer(db, batch_id, issuer_uid, current_user)}


@router.put("/batches/{batch_id}/issuers/{issuer_uid}", response_model=ApiResponse[SurveyIssuerRead])
def update_survey_issuer(
    batch_id: int,
    issuer_uid: str,
    payload: SurveyIssuerUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """更新批次内发包方信息。"""
    return {"data": survey_service.update_issuer(db, batch_id, issuer_uid, payload.model_dump(), current_user)}


@router.delete("/batches/{batch_id}/issuers/{issuer_uid}", status_code=status.HTTP_204_NO_CONTENT)
def delete_survey_issuer(
    batch_id: int,
    issuer_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """删除批次内发包方。"""
    survey_service.delete_issuer(db, batch_id, issuer_uid, current_user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/batches/{batch_id}/results/{contractor_uid}", response_model=ApiResponse[SurveyContractorRead])
def get_survey_result(
    batch_id: int,
    contractor_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """查询某户调查结果（基本信息与家庭成员等）。"""
    return {"data": survey_service.get_result(db, batch_id, contractor_uid, current_user)}


@router.get("/batches/{batch_id}/results/{contractor_uid}/parcels", response_model=ApiResponse[list[LandParcelItem]])
def get_survey_parcels(
    batch_id: int,
    contractor_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """查询某户调查地块列表。"""
    result = survey_service.get_result(db, batch_id, contractor_uid, current_user)
    cbfbm = result.get("code", "")
    return {"data": land_parcel_service.get_survey_parcels(db, result.get("batchId") or batch_id, cbfbm, current_user)}


@router.get("/batches/{batch_id}/results/{contractor_uid}/nearby-parcels", response_model=ApiResponse[list[dict]])
def get_survey_nearby_parcels(
    batch_id: int,
    contractor_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """本户承包地块周边（外扩 500m）的地块矢量，供前端绘制时捕捉吸附。"""
    result = survey_service.get_result(db, batch_id, contractor_uid, current_user)
    cbfbm = result.get("code", "")
    return {
        "data": land_parcel_service.get_nearby_survey_parcels(
            db, result.get("batchId") or batch_id, cbfbm, current_user
        )
    }


@router.get("/parcels/overview", response_model=ApiResponse[dict])
def get_parcels_overview(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, alias="pageSize", ge=1, le=200),
    keyword: str | None = Query(default=None),
    batch_id: int | None = Query(default=None, alias="batchId"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """建库中心 > 承包地块：以承包方为单位组织地块清单。"""
    return {
        "data": land_parcel_service.get_parcels_overview(
            db, page, page_size, keyword, current_user, batch_id=batch_id
        )
    }


@router.get("/parcels/orphans", response_model=ApiResponse[dict])
def get_orphan_parcels(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, alias="pageSize", ge=1, le=200),
    keyword: str | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """未挂接到任何承包户的地块（承包地块树形清单的兜底数据源）。"""
    return {
        "data": land_parcel_service.get_orphan_parcels(
            db, page, page_size, keyword, current_user
        )
    }


@router.post("/parcels/initialize", response_model=ApiResponse[dict])
def initialize_parcel_attributes(
    payload: SurveyParcelInitializeRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """承包地块数据初始化（对齐 CS 版承包台账-初始数据）。"""
    return {
        "data": survey_service.initialize_parcel_attributes(
            db, payload.model_dump(), current_user
        )
    }


@router.post("/parcels/calculate-area", response_model=ApiResponse[dict])
def calculate_parcel_areas(
    payload: SurveyParcelAreaCalculateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """面积量算（CS 初始数据-面积量算）：平面面积换算为实测/确权面积。"""
    return {
        "data": survey_service.calculate_parcel_areas(
            db, payload.model_dump(), current_user
        )
    }


@router.post("/parcels/truncate-area", response_model=ApiResponse[dict])
def truncate_parcel_areas(
    payload: SurveyParcelAreaTruncateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """面积截取（CS 初始数据-面积截取）：按小数位整理面积。"""
    return {
        "data": survey_service.truncate_parcel_areas(
            db, payload.model_dump(), current_user
        )
    }


@router.post("/parcels/initialize-code-boundary", response_model=ApiResponse[dict])
def initialize_parcel_code_boundary(
    payload: SurveyParcelCodeBoundaryRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """地块编码与四至获取（对齐 CS 版初始数据-地块编码/获取四至）。"""
    return {
        "data": survey_service.initialize_parcel_code_boundary(
            db, payload.model_dump(), current_user
        )
    }


@router.post("/parcels/initialize-survey-info", response_model=ApiResponse[dict])
def initialize_parcel_survey_info(
    payload: SurveyParcelSurveyInfoRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """地块调查信息初始化（对齐 CS 版初始数据-调查信息）。"""
    return {
        "data": survey_service.initialize_parcel_survey_info(
            db, payload.model_dump(), current_user
        )
    }


@router.post("/parcels/initialize-image-number", response_model=ApiResponse[dict])
def initialize_parcel_image_numbers(
    payload: SurveyParcelImageNumberRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """承包地块图幅编号初始化（对齐 CS 版承包台账-初始数据-图幅编号）。"""
    return {
        "data": survey_service.initialize_image_numbers(
            db, payload.model_dump(), current_user
        )
    }


@router.post("/parcels/analyze-basic-farmland", response_model=ApiResponse[dict])
def analyze_parcel_basic_farmland(
    payload: SurveyParcelBasicFarmlandRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """基本农田分析（CS 初始数据-基本农田）：与永久基本农田保护图斑空间相交。"""
    return {
        "data": survey_service.analyze_basic_farmland(
            db, payload.model_dump(), current_user
        )
    }


@router.post("/parcels/initialize-boundary", response_model=ApiResponse[dict])
def initialize_parcel_boundary(
    payload: SurveyParcelBoundaryInitializeRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """界址初始化（对齐 CS 版初始数据-界址数据）：批量生成界址点/界址线。"""
    return {
        "data": survey_service.initialize_parcels_boundary(
            db, payload.model_dump(), current_user
        )
    }


@router.post("/parcels/export-vector")
def export_parcel_vector(
    payload: ParcelVectorExportRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """承包地块矢量数据导出：承包地块 / 界址点 / 界址线（Shapefile / GDB）。"""
    from urllib.parse import quote

    from app.services.parcel_vector_export_service import (
        parcel_vector_export_service,
    )

    try:
        filename, content = parcel_vector_export_service.export(
            db,
            [item.model_dump() for item in payload.items],
            payload.layers,
            payload.format,
            current_user,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return Response(
        content=content,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.post("/parcels/export-docx")
def export_parcel_survey_docx(
    payload: ParcelSurveyExportRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """导出选中承包地块的《承包地块调查表》Word。

    单个地块直接返回 .docx；多个地块打包为 .zip（每地块一个 .docx）。
    """
    from app.services.parcel_survey_docx_service import (
        DOCX_MEDIA_TYPE,
        parcel_survey_docx_service,
    )

    files: list[tuple[str, bytes]] = []
    seen: set[tuple[str, str]] = set()
    for item in payload.items:
        key = (item.cbfbm.strip(), item.dkbm.strip())
        if key in seen:
            continue
        seen.add(key)
        try:
            content, filename = parcel_survey_docx_service.render(
                db,
                cbfbm=key[0],
                dkbm=key[1],
                batch_id=payload.batchId,
            )
        except ValueError as exc:
            logger.warning("parcel survey export skipped: %s", exc)
            continue
        files.append((filename, content))

    if not files:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="未找到可导出的承包地块调查表",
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
    zip_name = "承包地块调查表.zip"
    return Response(
        content=buffer.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(zip_name)}"
        },
    )


@router.post("/parcels/export-sketch-pdf")
def export_parcel_sketch_pdf(
    payload: ParcelSurveyExportRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """导出选中承包地块的《承包地块示意图》PDF。

    同一承包方合并为一个 PDF；多个承包方打包为 .zip。
    """
    groups: dict[str, set[str]] = {}
    for item in payload.items:
        cbfbm = item.cbfbm.strip()
        dkbm = item.dkbm.strip()
        if cbfbm and dkbm:
            groups.setdefault(cbfbm, set()).add(dkbm)
    if not groups:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="请选择承包地块"
        )

    files: list[tuple[str, bytes]] = []
    for cbfbm, dkbms in groups.items():
        try:
            html, contractor_name = _build_selected_sketch_html(
                db,
                cbfbm=cbfbm,
                dkbms=dkbms,
                batch_id=payload.batchId,
                current_user=current_user,
            )
        except ValueError as exc:
            logger.warning("parcel sketch export skipped: %s", exc)
            continue
        content = _html_to_pdf(html)
        stem = _safe_filename_stem(f"{cbfbm}{contractor_name}承包地块示意图")
        files.append((f"{stem}.pdf", content))

    if not files:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="未找到可导出的承包地块示意图",
        )

    if len(files) == 1:
        filename, content = files[0]
        return Response(
            content=content,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"
            },
        )

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for filename, content in files:
            archive.writestr(filename, content)
    zip_name = "承包地块示意图.zip"
    return Response(
        content=buffer.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(zip_name)}"
        },
    )


@router.get("/batches/{batch_id}/results/{contractor_uid}/parcels/{dkbm}/boundary", response_model=ApiResponse[SurveyParcelBoundaryRead])
def get_survey_parcel_boundary(
    batch_id: int,
    contractor_uid: str,
    dkbm: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """读取地块的界址点 / 界址线（含已维护的界标类型、界址线类别与位置）。"""
    return {
        "data": survey_service.get_parcel_boundary(
            db, batch_id, contractor_uid, dkbm, current_user
        )
    }


@router.put("/batches/{batch_id}/results/{contractor_uid}/parcels/{dkbm}/boundary", response_model=ApiResponse[SurveyParcelBoundaryRead])
def save_survey_parcel_boundary(
    batch_id: int,
    contractor_uid: str,
    dkbm: str,
    payload: SurveyParcelBoundaryUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """保存地块的界址点 / 界址线属性。

    点位与边的结构来自地块图形，前端按显示序号 (``J1..Jn``) 回传属性；
    界址点与界址线是独立实体，共点共线在库内复用同一条记录，不会重复生成。
    """
    return {
        "data": survey_service.save_parcel_boundary(
            db, batch_id, contractor_uid, dkbm, payload.model_dump(), current_user
        )
    }


@router.post("/batches/{batch_id}/results/{contractor_uid}/parcels/validate-geometry", response_model=ApiResponse[SurveyParcelGeometryValidateRead])
def validate_survey_parcel_geometry(
    batch_id: int,
    contractor_uid: str,
    payload: SurveyParcelGeometryValidateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """校验地块几何（自相交、闭合等）。"""
    logger.info(
        "survey.validate_geometry endpoint called batch_id=%s contractor_uid=%s geometry_type=%s local_parcel_count=%s",
        batch_id,
        contractor_uid,
        payload.geometry.get("type") if isinstance(payload.geometry, dict) else None,
        len(payload.localParcels or []),
    )
    return {
        "data": survey_service.validate_parcel_geometry(
            db,
            batch_id,
            contractor_uid,
            payload.model_dump(),
            current_user,
        )
    }


@router.post("/batches/{batch_id}/results/{contractor_uid}/parcels/preview-split", response_model=ApiResponse[SurveySplitParcelPreviewRead])
def preview_survey_split_parcel(
    batch_id: int,
    contractor_uid: str,
    payload: SurveySplitParcelRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """预览地块切割结果（不落库）。"""
    return {
        "data": survey_service.preview_split_parcel(
            db,
            batch_id,
            contractor_uid,
            payload.model_dump(),
            current_user,
        )
    }


@router.get("/batches/{batch_id}/results/{contractor_uid}/parcels/next-code", response_model=ApiResponse[dict])
def generate_next_survey_parcel_code(
    batch_id: int,
    contractor_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """生成下一个可用地块编码。"""
    return {
        "data": survey_service.generate_next_parcel_code(
            db,
            batch_id,
            contractor_uid,
            current_user,
        )
    }


@router.post("/batches/{batch_id}/results/{contractor_uid}/parcels/persist", response_model=ApiResponse[dict])
def persist_survey_pending_operation(
    batch_id: int,
    contractor_uid: str,
    payload: SurveyPendingOperation,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """把一条「待保存」的地块操作立即落库（目前仅支持新增地块）。

    场景：新增地块后要马上维护界址点 / 界址线，而界址点是从库里的地块图形
    （`survey_dk_result.geom`）推导的，地块不落库就没有宿体。走这个入口
    只需把这一行落库，不必把整份调查结果提交一遍（那会连带触发承包方必填校验、
    推进调查状态并关闭弹窗）。
    """
    return {
        "data": survey_service.persist_pending_operation(
            db,
            batch_id,
            contractor_uid,
            payload.model_dump(),
            current_user,
        )
    }


@router.get("/batches/{batch_id}/results/{contractor_uid}/phase2", response_model=ApiResponse[dict])
def get_survey_phase2_context(
    batch_id: int,
    contractor_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """获取二阶段（合同与登记）上下文数据。"""
    return {"data": survey_service.get_phase2_context(db, batch_id, contractor_uid, current_user)}


@router.post("/batches/{batch_id}/results/{contractor_uid}/tags/refresh", response_model=ApiResponse[list])
def refresh_survey_tags(
    batch_id: int,
    contractor_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """刷新某户自动标签。"""
    return {"data": survey_service.refresh_auto_tags(db, batch_id, contractor_uid, current_user)}


@router.post("/batches/{batch_id}/results/{contractor_uid}/tags", response_model=ApiResponse[dict], status_code=status.HTTP_201_CREATED)
def create_survey_tag(
    batch_id: int,
    contractor_uid: str,
    payload: SurveyTagCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """新增某户手工标签。"""
    return {"data": survey_service.create_manual_tag(db, batch_id, contractor_uid, payload.model_dump(), current_user)}


@router.post("/tags/{tag_id}/disable", response_model=ApiResponse[dict])
def disable_survey_tag(
    tag_id: int,
    payload: SurveyTagDisable,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """停用标签（可填停用原因）。"""
    return {"data": survey_service.disable_tag(db, tag_id, payload.disabledReason, current_user)}


@router.post("/batches/{batch_id}/results/{contractor_uid}/restructures", response_model=ApiResponse[dict], status_code=status.HTTP_201_CREATED)
def create_survey_restructure(
    batch_id: int,
    contractor_uid: str,
    payload: SurveyRestructureCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """保存结构变更操作（互换/划转/分户/合户/注销/地块变更统一入口，先入待保存）。"""
    return {"data": survey_service.save_restructure(db, batch_id, contractor_uid, payload.model_dump(), current_user)}


@router.put("/restructures/{restructure_id}", response_model=ApiResponse[dict])
def update_survey_restructure(
    restructure_id: int,
    payload: SurveyRestructureCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """更新待保存结构变更。"""
    return {"data": survey_service.update_restructure(db, restructure_id, payload.model_dump(), current_user)}


@router.delete("/restructures/{restructure_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_survey_restructure(
    restructure_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """删除待保存结构变更。"""
    survey_service.delete_restructure(db, restructure_id, current_user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/batches/{batch_id}/results/{contractor_uid}/authorizations", response_model=ApiResponse[dict], status_code=status.HTTP_201_CREATED)
def create_survey_authorization(
    batch_id: int,
    contractor_uid: str,
    payload: SurveyAuthorizationCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """保存委托代理授权信息。"""
    return {"data": survey_service.save_authorization(db, batch_id, contractor_uid, payload.model_dump(), current_user)}


@router.put("/authorizations/{authorization_id}", response_model=ApiResponse[dict])
def update_survey_authorization(
    authorization_id: int,
    payload: SurveyAuthorizationCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """更新委托代理授权信息。"""
    return {"data": survey_service.update_authorization(db, authorization_id, payload.model_dump(), current_user)}


@router.post("/authorizations/{authorization_id}/file", response_model=ApiResponse[dict])
async def upload_survey_authorization_file(
    authorization_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """上传授权书文件。"""
    return {"data": await survey_service.upload_authorization_file(db, authorization_id, file, current_user)}


@router.get("/authorizations/{authorization_id}/file")
def download_survey_authorization_file(
    authorization_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """下载授权书文件。"""
    item = survey_service.get_authorization_file(db, authorization_id, current_user)
    return FileResponse(path=Path(item.storage_path), media_type=item.content_type or "application/octet-stream", filename=item.original_name or "authorization")


@router.get("/authorizations/{authorization_id}/template")
def download_survey_authorization_template(
    authorization_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """生成并下载授权书模板。"""
    filename, content = survey_service.build_authorization_template(db, authorization_id, current_user)
    return Response(
        content=content,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/authorizations/{authorization_id}/revoke", response_model=ApiResponse[dict])
def revoke_survey_authorization(
    authorization_id: int,
    payload: SurveyAuthorizationRevoke,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """撤销委托代理授权（填原因）。"""
    return {"data": survey_service.revoke_authorization(db, authorization_id, payload.revokeReason, current_user)}


@router.get("/attachment-categories", response_model=ApiResponse[list[dict]])
def list_survey_attachment_categories(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """调查附件上传时的类别选项，配置入口在「附件组管理」页（见 app/domain/survey_attachment.py）。"""
    return {"data": survey_service.list_attachment_categories(db, current_user)}


@router.post("/batches/{batch_id}/results/{contractor_uid}/attachments", response_model=ApiResponse[dict], status_code=status.HTTP_201_CREATED)
async def upload_survey_attachment(
    batch_id: int,
    contractor_uid: str,
    category: str = Form(...),
    description: str | None = Form(default=None),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """上传调查结果附件。"""
    return {"data": await survey_service.upload_attachment(db, batch_id, contractor_uid, category, description, file, current_user)}


@router.get("/attachments/{attachment_id}/download")
def download_survey_attachment(
    attachment_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """下载调查结果附件。"""
    item = survey_service.get_attachment(db, attachment_id, current_user)
    return FileResponse(path=Path(item.storage_path), media_type=item.content_type or "application/octet-stream", filename=item.original_name)


@router.delete("/attachments/{attachment_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_survey_attachment(
    attachment_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """删除调查结果附件。"""
    survey_service.delete_attachment(db, attachment_id, current_user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/batches/{batch_id}/results/{contractor_uid}/generate-request", response_model=ApiResponse[dict])
def generate_request_from_survey_result(
    batch_id: int,
    contractor_uid: str,
    payload: SurveyGenerateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("requests.manage")),
):
    """从调查结果生成业务申请单。"""
    return {"data": survey_service.generate_request_from_result(db, batch_id, contractor_uid, payload.model_dump(), current_user)}


@router.get("/batches/{batch_id}/changes", response_model=ApiResponse[PageResponse[SurveyChangeRecordRead]])
def list_survey_changes(
    batch_id: int,
    contractor_uid: str | None = Query(default=None, alias="contractorUid"),
    region_code: str | None = Query(default=None, alias="regionCode"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """查询批次结构变更台账（互换/划转/切割等）。"""
    return {
        "data": survey_service.list_changes(
            db,
            batch_id=batch_id,
            contractor_uid=contractor_uid,
            region_code=region_code,
            page=page,
            page_size=page_size,
            current_user=current_user,
        )
    }


@router.get("/batches/{batch_id}/export-results.zip")
def export_survey_results(
    batch_id: int,
    region_code: str | None = Query(default=None, alias="regionCode"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """打包导出批次调查结果 zip。"""
    filename, content = survey_service.build_results_zip(db, batch_id, current_user, region_code)
    return Response(
        content=content,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ── 承包方调查表 Excel 导入 / 导出（2026-11-03）──────────────────────────────
@router.get("/batches/{batch_id}/contractors-xls")
def export_contractor_survey_xls(
    batch_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """导出批次承包方调查表 xls（同步）。"""
    from urllib.parse import quote

    filename, content = survey_service.export_contractors_xls(db, batch_id, current_user)
    return Response(
        content=content,
        media_type="application/vnd.ms-excel",
        headers={
            # 中文文件名走 RFC 5987 filename*；filename 只作不支持时的 ASCII 兜底
            "Content-Disposition": f"attachment; filename=\"contractor_survey.xls\"; filename*=UTF-8''{quote(filename)}",
        },
    )


@router.post("/batches/{batch_id}/contractors-xls/preview")
async def preview_contractor_survey_xls(
    batch_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """预览承包方调查表 xls 导入内容（不入库）。"""
    content = await file.read()
    return {"data": survey_service.preview_contractor_xls_import(db, batch_id, current_user, content)}


@router.post("/batches/{batch_id}/contractors-xls/import")
async def import_contractor_survey_xls(
    batch_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """导入承包方调查表 xls。"""
    content = await file.read()
    return {"data": survey_service.import_contractors_xls(db, batch_id, current_user, content)}


@router.post("/batches/{batch_id}/contractors-export")
def export_contractor_documents(
    batch_id: int,
    payload: ContractorDocumentExportRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """按勾选的承包方批量导出调查表、声明书与测绘申请书。"""
    from urllib.parse import quote

    from app.services.contractor_document_export_service import (
        contractor_document_export_service,
    )

    filename, content, media_type = contractor_document_export_service.export(
        db,
        batch_id,
        payload.contractorUids,
        payload.documents,
        current_user,
        group_by_issuer=payload.groupByIssuer,
    )
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"
        },
    )


@router.post("/batches/{batch_id}/contractors-batch-maintain", response_model=ApiResponse[dict])
def batch_maintain_contractors(
    batch_id: int,
    payload: ContractorBatchMaintainRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """批量维护勾选承包方的基本信息 / 调查信息（只更新提交的字段）。"""
    dumped = payload.model_dump(exclude_unset=True)
    return {
        "data": survey_service.batch_maintain_contractors(
            db,
            batch_id,
            payload.contractorUids,
            dumped.get("basic"),
            dumped.get("survey"),
            current_user,
        )
    }


@router.post("/batches/{batch_id}/contractors-lock", response_model=ApiResponse[dict])
def lock_contractors(
    batch_id: int,
    payload: ContractorLockRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """批量锁定/解锁承包方（CS 版锁户）。"""
    return {
        "data": survey_service.set_result_locks(
            db,
            batch_id,
            [item.model_dump() for item in payload.items],
            current_user,
        )
    }


@router.get("/batches/{batch_id}/contractor-relations/check", response_model=ApiResponse[dict])
def check_contractor_relations(
    batch_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """家庭关系检查（对齐 CS 版家庭关系处理）。"""
    from app.services.contractor_relation_service import contractor_relation_service

    return {"data": contractor_relation_service.check(db, batch_id, current_user)}


@router.post("/batches/{batch_id}/contractor-relations/replace", response_model=ApiResponse[dict])
def replace_contractor_relations(
    batch_id: int,
    payload: ContractorRelationReplaceRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """批量替换家庭关系（对齐 CS 版家庭关系处理）。"""
    from app.services.contractor_relation_service import contractor_relation_service

    return {
        "data": contractor_relation_service.replace(
            db,
            batch_id,
            payload.fromRelation,
            payload.toRelation,
            current_user,
        )
    }


@router.post("/batches/{batch_id}/contractor-relations/repair-members", response_model=ApiResponse[dict])
def repair_contractor_members(
    batch_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """家庭成员关联修复（对齐 CS 版数据修复-家庭成员修复）。"""
    from app.services.contractor_relation_service import contractor_relation_service

    return {"data": contractor_relation_service.repair_members(db, batch_id, current_user)}


@router.post("/batches/{batch_id}/forms-export")
def export_batch_forms(
    batch_id: int,
    payload: BatchFormsExportRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """按选中发包方批量导出调查表单（承包台账/调查报表）。"""
    from urllib.parse import quote

    from app.services.batch_form_export_service import batch_form_export_service

    filename, content, media_type = batch_form_export_service.export(
        db,
        batch_id,
        payload.issuerUids,
        payload.forms,
        current_user,
    )
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"
        },
    )


# ── 承包地块导入：地块调查表 / 摸底核实表 / 矢量图斑 ────────────────────────


@router.post("/batches/{batch_id}/parcel-imports/preview", response_model=ApiResponse[dict])
async def preview_parcel_import(
    batch_id: int,
    importType: str = Form(...),
    mode: str = Form("merge"),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """预览地块导入内容（不入库）。"""
    from app.services.parcel_import_service import parcel_import_service

    content = await file.read()
    return {
        "data": parcel_import_service.preview(
            db, batch_id, importType, content, mode, current_user
        )
    }


@router.post("/batches/{batch_id}/parcel-imports", response_model=ApiResponse[dict])
async def import_parcels(
    batch_id: int,
    importType: str = Form(...),
    mode: str = Form("merge"),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """导入地块数据。"""
    from app.services.parcel_import_service import parcel_import_service

    content = await file.read()
    return {
        "data": parcel_import_service.import_data(
            db, batch_id, importType, content, mode, current_user
        )
    }


# ── 后台任务版导出 / 导入（大数据量不超时，前端轮询进度）──────────────────

@router.post("/batches/{batch_id}/contractors-xls/export-jobs")
def start_contractor_xls_export_job(
    batch_id: int,
    current_user: User = Depends(require_permission("contractors.view")),
):
    """启动承包方调查表导出后台任务。"""
    from app.services.survey import xls_jobs

    job = xls_jobs.start_export_job(batch_id, current_user.id)
    return {"data": {"jobId": job["id"]}}


@router.get("/batches/{batch_id}/contractors-xls/export-jobs/{job_id}")
def get_contractor_xls_export_job(
    batch_id: int,
    job_id: str,
    current_user: User = Depends(require_permission("contractors.view")),
):
    """查询承包方调查表导出任务状态。"""
    from app.services.survey import xls_jobs

    job = xls_jobs.get_job(job_id)
    if job is None or job["batchId"] != batch_id:
        raise HTTPException(status_code=404, detail="导出任务不存在或已过期")
    return {"data": xls_jobs.job_public_view(job)}


@router.get("/batches/{batch_id}/contractors-xls/export-jobs/{job_id}/download")
def download_contractor_xls_export_job(
    batch_id: int,
    job_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """下载承包方调查表导出文件。"""
    from urllib.parse import quote

    from app.services.survey import xls_jobs

    job = xls_jobs.get_job(job_id)
    if job is None or job["batchId"] != batch_id or job["status"] != "done":
        raise HTTPException(status_code=404, detail="导出任务不存在、未完成或已过期")
    # 下载人 ≠ 任务创建人时再校验一次区域权限
    batch = survey_service._ensure_batch(db, batch_id)
    from app.services.data_access_service import data_access_service

    data_access_service.ensure_region_filter_in_scope(
        current_user, batch.region_code, detail="当前批次区域不在可导出范围内"
    )
    return Response(
        content=job["content"],
        media_type="application/vnd.ms-excel",
        headers={
            "Content-Disposition": f"attachment; filename=\"contractor_survey.xls\"; filename*=UTF-8''{quote(job['filename'])}",
        },
    )


@router.post("/batches/{batch_id}/contractors-xls/import-jobs")
async def start_contractor_xls_import_job(
    batch_id: int,
    file: UploadFile = File(...),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """启动承包方调查表导入后台任务。"""
    from app.services.survey import xls_jobs

    content = await file.read()
    job = xls_jobs.start_import_job(batch_id, current_user.id, content)
    return {"data": {"jobId": job["id"]}}


@router.get("/batches/{batch_id}/contractors-xls/import-jobs/{job_id}")
def get_contractor_xls_import_job(
    batch_id: int,
    job_id: str,
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """查询承包方调查表导入任务状态。"""
    from app.services.survey import xls_jobs

    job = xls_jobs.get_job(job_id)
    if job is None or job["batchId"] != batch_id:
        raise HTTPException(status_code=404, detail="导入任务不存在或已过期")
    return {"data": xls_jobs.job_public_view(job)}


@router.get("/batches/{batch_id}/results/{contractor_uid}/diffs", response_model=ApiResponse[PageResponse[SurveyChangeDiffRead]])
def list_survey_diffs(
    batch_id: int,
    contractor_uid: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """查询某户调查差异（与原库对比）。"""
    return {
        "data": survey_service.list_diffs(
            db,
            batch_id=batch_id,
            contractor_uid=contractor_uid,
            page=page,
            page_size=page_size,
            current_user=current_user,
        )
    }


@router.put("/batches/{batch_id}/results/{contractor_uid}", response_model=ApiResponse[dict])
def update_survey_result(
    batch_id: int,
    contractor_uid: str,
    payload: SurveyContractorUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """更新某户调查结果（基本信息/家庭成员/状态）。"""
    return {"data": survey_service.update_result(db, batch_id, contractor_uid, payload.model_dump(), current_user)}


@router.delete("/batches/{batch_id}/results/{contractor_uid}", status_code=status.HTTP_204_NO_CONTENT)
def delete_survey_result(
    batch_id: int,
    contractor_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """删除调查承包方（连带成员、地块、合同等派生数据）。"""
    survey_service.delete_result(db, batch_id, contractor_uid, current_user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/batches/{batch_id}/results/{contractor_uid}/confirm", response_model=ApiResponse[SurveyContractorRead])
def confirm_survey_result(
    batch_id: int,
    contractor_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """确认调查结果（定案并锁定该户）。"""
    return {"data": survey_service.confirm_result(db, batch_id, contractor_uid, current_user)}


@router.post("/batches/{batch_id}/results/{contractor_uid}/unconfirm", response_model=ApiResponse[SurveyContractorRead])
def unconfirm_survey_result(
    batch_id: int,
    contractor_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("survey_result.unconfirm")),
):
    """撤回已确认的调查成果（权限：survey_result.unconfirm，默认仅平台管理员）。

    仅当该户当前为 confirmed 时生效；撤回后回到 surveyed 可编辑态。
    """
    return {"data": survey_service.unconfirm_result(db, batch_id, contractor_uid, current_user)}


@router.post("/batches/{batch_id}/tasks/{contractor_uid}/skip", response_model=ApiResponse[SurveyTaskRead])
def skip_survey_task(
    batch_id: int,
    contractor_uid: str,
    payload: SurveyTaskSkip,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """跳过某户调查任务（填跳过原因）。"""
    return {"data": survey_service.skip_task(db, batch_id, contractor_uid, payload.skipReason, current_user)}


# ── 合同信息 ──────────────────────────────────────────

def _get_cbhtbm_for_contractor(db: Session, cbfbm: str, batch_id: int) -> str | None:
    """Find a contract code for a contractor."""
    cbhtbm = db.scalar(
        sa_select(SurveyCbdkxxResult.cbhtbm)
        .where(
            SurveyCbdkxxResult.cbfbm == cbfbm,
            SurveyCbdkxxResult.result_status != "removed",
        )
        .limit(1)
    )
    if not cbhtbm:
        cbhtbm = db.scalar(
            sa_select(SurveyCbdkxxBase.cbhtbm)
            .where(SurveyCbdkxxBase.cbfbm == cbfbm)
            .limit(1)
        )
    return cbhtbm


def _get_survey_contract_summary(db: Session, cbfbm: str, cbhtbm: str, batch_id: int) -> dict:
    """Build contract preview summary from survey parcel relations."""
    relations = db.scalars(
        sa_select(SurveyCbdkxxResult).where(
            SurveyCbdkxxResult.cbfbm == cbfbm,
            SurveyCbdkxxResult.cbhtbm == cbhtbm,
            SurveyCbdkxxResult.result_status != "removed",
        )
    ).all()
    if not relations:
        relations = db.scalars(
            sa_select(SurveyCbdkxxBase).where(
                SurveyCbdkxxBase.batch_id == batch_id,
                SurveyCbdkxxBase.cbfbm == cbfbm,
                SurveyCbdkxxBase.cbhtbm == cbhtbm,
            )
        ).all()
    total_area = sum(float(item.htmj or 0) for item in relations)
    return {
        "cbdkzs": len(relations),
        "htzmj": total_area if relations else None,
        "htzmjm": total_area / 666.67 if relations and total_area else None,
        "cbfs": relations[0].cbjyqqdfs if relations else None,
        "fbfbm": relations[0].fbfbm if relations else None,
    }


def _fmt_area_mu(value) -> str:
    if value in (None, ""):
        return ""
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return str(value)


def _parcel_area_mu(parcel: dict) -> float:
    for key in ("htmjm", "scmj_mu"):
        value = parcel.get(key)
        if value not in (None, ""):
            try:
                return float(value)
            except (TypeError, ValueError):
                pass
    value = parcel.get("htmj") or parcel.get("scmj")
    try:
        return float(value) / 666.67 if value not in (None, "") else 0.0
    except (TypeError, ValueError):
        return 0.0


def _fmt_date_cn(value: date) -> str:
    return f"{value.year}年{value.month:02d}月{value.day:02d}日"


_BROWSER_CANDIDATES = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
)


def _find_pdf_browser() -> str | None:
    for candidate in _BROWSER_CANDIDATES:
        if os.path.exists(candidate):
            return candidate
    return None


def _html_to_pdf(html: str) -> bytes:
    """用无头 Edge/Chrome 把打印版 HTML 转成 PDF（地块示意图）。"""
    browser = _find_pdf_browser()
    if not browser:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="未找到 Edge/Chrome，无法生成地块示意图 PDF",
        )
    with tempfile.TemporaryDirectory(prefix="parcel_sketch_") as tmp:
        html_path = Path(tmp) / "sketch.html"
        pdf_path = Path(tmp) / "sketch.pdf"
        profile_path = Path(tmp) / "profile"
        html_path.write_text(html, encoding="utf-8")
        command = [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            f"--user-data-dir={profile_path}",
            f"--print-to-pdf={pdf_path}",
            "--print-to-pdf-no-header",
            "--virtual-time-budget=4000",
            html_path.as_uri(),
        ]
        try:
            subprocess.run(command, capture_output=True, timeout=90, check=False)
        except subprocess.TimeoutExpired as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="地块示意图 PDF 生成超时",
            ) from exc
        if not pdf_path.exists():
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="地块示意图 PDF 生成失败",
            )
        return pdf_path.read_bytes()


# 示意图只画当前有效地块：removed / split_source 是历史条目（由
# get_survey_parcels 为列表页与撤回切割补出），画上去会与调查表的地块数/
# 总面积对不上。口径与 contract_template_service.build_plot_sketch_data 一致。
_SKETCH_EXCLUDED_RESULT_STATUSES = {"removed", "split_source"}


def _sketch_visible_parcels(parcels: list[dict]) -> list[dict]:
    return [
        parcel for parcel in parcels
        if parcel.get("resultStatus") not in _SKETCH_EXCLUDED_RESULT_STATUSES
    ]


def _safe_filename_stem(value: str) -> str:
    return "".join("_" if char in '\\/:*?"<>|' else char for char in value)


def _build_selected_sketch_html(
    db: Session,
    *,
    cbfbm: str,
    dkbms: set[str],
    batch_id: int | None,
    current_user: User,
) -> tuple[str, str]:
    contractor = db.scalars(
        sa_select(SurveyCbfResult)
        .where(SurveyCbfResult.cbfbm == cbfbm)
        .order_by(SurveyCbfResult.id.desc())
    ).first()
    data_batch_id = batch_id or 0
    parcels = _sketch_visible_parcels(land_parcel_service.get_survey_parcels(
        db, data_batch_id, cbfbm, current_user
    ))
    if not parcels:
        raise ValueError(f"未找到承包地块：{cbfbm}")
    if dkbms and not any((parcel.get("dkbm") or "") in dkbms for parcel in parcels):
        raise ValueError(f"未找到承包地块：{cbfbm}")

    nearby_parcels = land_parcel_service.get_nearby_survey_parcels(
        db, data_batch_id, cbfbm, current_user
    )
    today_text = _fmt_date_cn(date.today())
    notice_reviewer = (getattr(contractor, "gsshr", "") or "") if contractor else ""
    review_date_raw = getattr(contractor, "gsshrq", None) if contractor else None
    survey_date_raw = getattr(contractor, "cbfdcrq", None) if contractor else None
    review_date_cn = (
        _fmt_date_cn(review_date_raw.date() if hasattr(review_date_raw, "date") else review_date_raw)
        if review_date_raw
        else (
            _fmt_date_cn(survey_date_raw.date() if hasattr(survey_date_raw, "date") else survey_date_raw)
            if survey_date_raw
            else ""
        )
    )

    sketch_plots = []
    total_area = 0.0
    # 按户输出：选中地块只用于确定“户”，图内展示该户全部承包地块。
    for parcel in parcels:
        area_mu = _parcel_area_mu(parcel)
        total_area += area_mu
        sketch_plots.append(
            {
                "code": (parcel.get("dkbm") or "")[14:] or parcel.get("dkbm") or "",
                "dkbm": parcel.get("dkbm") or "",
                "area": _fmt_area_mu(area_mu),
                "north": parcel.get("dkbz") or "",
                "south": parcel.get("dknz") or "",
                "west": parcel.get("dkxz") or "",
                "east": parcel.get("dkdz") or "",
                "geometry": parcel.get("geometry"),
            }
        )

    contractor_name = (getattr(contractor, "cbfmc", "") or "") if contractor else ""
    html = contract_template_service.render_plot_sketch_map(
        db,
        region_code=cbfbm,
        contractor_name=contractor_name,
        contractor_code=cbfbm,
        total_plots=len(parcels),
        total_area=_fmt_area_mu(total_area),
        sketch_plots=sketch_plots,
        overview_plots=nearby_parcels,
        highlight_plots=sketch_plots,
        village_name=(getattr(contractor, "group_region_name", "") or "") if contractor else "",
        auditor=f"审核者：{notice_reviewer}　{review_date_cn}" if notice_reviewer and review_date_cn else "",
        mapper=f"制图者：{notice_reviewer}　{review_date_cn}" if notice_reviewer and review_date_cn else "",
        publisher="",
        compile_unit=dictionary_service.get_setting(
            db, SURVEY_ORG_DICT_TYPE, DEFAULT_SURVEY_ORG,
        ),
        audit_date=review_date_cn or today_text,
        map_date=review_date_cn or today_text,
    )
    return html, contractor_name


@router.get("/batches/{batch_id}/results/{contractor_uid}/contract", response_model=ApiResponse[SurveyContractRead | None])
def get_survey_contract(
    batch_id: int,
    contractor_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """获取某户承包合同数据与渲染后的合同 HTML。"""
    result = survey_service.get_result(db, batch_id, contractor_uid, current_user)
    cbfbm = result.get("code", "")
    data_batch_id = result.get("batchId") or batch_id
    cbhtbm = _get_cbhtbm_for_contractor(db, cbfbm, data_batch_id)
    if not cbhtbm:
        return {"data": None}

    contract = db.scalar(sa_select(Cbht).where(Cbht.cbhtbm == cbhtbm))
    survey_summary = _get_survey_contract_summary(db, cbfbm, cbhtbm, data_batch_id)
    rendered = contract_template_service.render_survey_contract(
        db, cbhtbm=cbhtbm, batch_id=data_batch_id, cbfbm=cbfbm,
    )
    return {
        "data": {
            "cbhtbm": cbhtbm,
            "ycbhtbm": contract.ycbhtbm if contract else None,
            "fbfbm": (contract.fbfbm if contract else None) or survey_summary["fbfbm"],
            "fbfmc": None,
            "cbfbm": contract.cbfbm if contract else cbfbm,
            "cbfs": (contract.cbfs if contract else None) or survey_summary["cbfs"],
            "cbqxq": str(contract.cbqxq) if contract and contract.cbqxq else None,
            "cbqxz": str(contract.cbqxz) if contract and contract.cbqxz else None,
            "htzmj": (float(contract.htzmj) if contract and contract.htzmj else None) or survey_summary["htzmj"],
            "htzmjm": (float(contract.htzmjm) if contract and contract.htzmjm else None) or survey_summary["htzmjm"],
            "cbdkzs": (contract.cbdkzs if contract else None) or survey_summary["cbdkzs"],
            "qdsj": str(contract.qdsj) if contract and contract.qdsj else None,
            "renderedHtml": rendered,
        }
    }


@router.get("/batches/{batch_id}/results/{contractor_uid}/registration-application")
def get_registration_application(
    batch_id: int,
    contractor_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """渲染某户登记申请书 HTML。"""
    result = survey_service.get_result(db, batch_id, contractor_uid, current_user)
    cbfbm = result.get("code", "")
    data_batch_id = result.get("batchId") or batch_id
    rendered = contract_template_service.render_registration_application(
        db, batch_id=data_batch_id, cbfbm=cbfbm, contractor_uid=contractor_uid,
    )
    return {
        "data": {
            "renderedHtml": rendered,
        }
    }


# ── 两张摸底表（2026-10-09 礼泉试点；2026-10-10 简化） ──────────────────────
# 《包地变化摸底表》：纯现有数据推导，无独立存储与录入界面。
# 《家庭成员变化摸底表》：填写入口在「承包方及其家庭成员」面板的成员行
# 「摸底」按钮，数据随 update_result 提交（services/survey/result.py）；
# 这里只保留打印入口。


@router.get("/batches/{batch_id}/results/{contractor_uid}/land-change-sheet/print")
def print_land_change_sheet(
    batch_id: int,
    contractor_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """《承包方包地变化情况摸底表》打印 HTML。"""
    result = survey_service.get_result(db, batch_id, contractor_uid, current_user)
    cbfbm = result.get("code", "")
    rendered = contract_template_service.render_land_change_sheet(db, cbfbm=cbfbm)
    return Response(content=rendered, media_type="text/html; charset=utf-8")


@router.get("/batches/{batch_id}/results/{contractor_uid}/member-change-sheet/print")
def print_member_change_sheet(
    batch_id: int,
    contractor_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """《承包农户家庭成员变化情况摸底表》打印 HTML。"""
    result = survey_service.get_result(db, batch_id, contractor_uid, current_user)
    cbfbm = result.get("code", "")
    rendered = contract_template_service.render_member_change_sheet(db, cbfbm=cbfbm)
    return Response(content=rendered, media_type="text/html; charset=utf-8")


@router.get("/batches/{batch_id}/results/{contractor_uid}/cadastral-survey")
def get_cadastral_survey(
    batch_id: int,
    contractor_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """Render the 地籍调查表 for one contractor.

    一户一整套：封面 + 发包方调查表 + 承包方调查表 + 每地块一套
    （承包地块调查表 + 界址点坐标成果表）。
    """
    result = survey_service.get_result(db, batch_id, contractor_uid, current_user)
    cbfbm = result.get("code", "")
    data_batch_id = result.get("batchId") or batch_id
    rendered = contract_template_service.render_cadastral_survey(
        db, cbfbm=cbfbm, batch_id=data_batch_id,
    )
    return {
        "data": {
            "cbfbm": cbfbm,
            "cbfmc": result.get("name") or result.get("cbfmc") or "",
            "renderedHtml": rendered,
        }
    }


@router.get("/batches/{batch_id}/results/{contractor_uid}/plot-sketch-map", response_model=ApiResponse[SurveyPlotSketchMapRead])
def get_survey_plot_sketch_map(
    batch_id: int,
    contractor_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """渲染某户承包地块示意图。"""
    result = survey_service.get_result(db, batch_id, contractor_uid, current_user)
    cbfbm = result.get("code", "")
    data_batch_id = result.get("batchId") or batch_id
    parcels = _sketch_visible_parcels(land_parcel_service.get_survey_parcels(
        db, data_batch_id, cbfbm, current_user
    ))
    nearby_parcels = land_parcel_service.get_nearby_survey_parcels(db, data_batch_id, cbfbm, current_user)
    today_text = _fmt_date_cn(date.today())
    notice_reviewer = result.get("publicNoticeReviewer") or ""
    notice_review_date_raw = result.get("publicNoticeReviewDate")
    survey_date_raw = result.get("surveyDate")
    review_date_cn = _fmt_date_cn(date.fromisoformat(notice_review_date_raw)) if notice_review_date_raw else ( _fmt_date_cn(date.fromisoformat(survey_date_raw)) if survey_date_raw else "" )

    sketch_plots = []
    for parcel in parcels:
        area_mu = _parcel_area_mu(parcel)
        sketch_plots.append({
            "code": (parcel.get("dkbm") or "")[14:] or parcel.get("dkbm") or "",
            "dkbm": parcel.get("dkbm") or "",
            "area": _fmt_area_mu(area_mu),
            "north": parcel.get("dkbz") or "",
            "south": parcel.get("dknz") or "",
            "west": parcel.get("dkxz") or "",
            "east": parcel.get("dkdz") or "",
            "geometry": parcel.get("geometry"),
        })

    total_area = sum(_parcel_area_mu(parcel) for parcel in parcels)
    rendered = contract_template_service.render_plot_sketch_map(
        db,
        region_code=cbfbm,
        contractor_name=result.get("name") or result.get("cbfmc") or "",
        contractor_code=cbfbm,
        total_plots=len(parcels),
        total_area=_fmt_area_mu(total_area),
        sketch_plots=sketch_plots,
        overview_plots=nearby_parcels,
        highlight_plots=sketch_plots,
        village_name=result.get("groupRegionName") or "",
        auditor=f"审核者：{notice_reviewer}　{review_date_cn}" if notice_reviewer and review_date_cn else "",
        mapper=f"制图者：{notice_reviewer}　{review_date_cn}" if notice_reviewer and review_date_cn else "",
        publisher="",
        compile_unit=dictionary_service.get_setting(
            db, SURVEY_ORG_DICT_TYPE, DEFAULT_SURVEY_ORG,
        ),
        audit_date=review_date_cn or today_text,
        map_date=review_date_cn or today_text,
    )
    return {
        "data": {
            "cbfbm": cbfbm,
            "cbfmc": result.get("name") or result.get("cbfmc") or "",
            "plotCount": len(parcels),
            "totalArea": _fmt_area_mu(total_area),
            "renderedHtml": rendered,
        }
    }


@router.post("/batches/{batch_id}/results/{contractor_uid}/contract/print")
def print_survey_contract(
    batch_id: int,
    contractor_uid: str,
    payload: SurveyContractPrint | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """打印指定合同；不传 cbhtbm 时打印现行合同（没有延包合同就是上次承包合同）。"""
    result = survey_service.get_result(db, batch_id, contractor_uid, current_user)
    cbfbm = result.get("code", "")
    data_batch_id = result.get("batchId") or batch_id
    catalog = survey_service.list_survey_contracts(db, batch_id, contractor_uid, current_user)
    cbhtbm = (payload.cbhtbm if payload else None) or catalog.get("currentCode") or catalog.get("originalCode")
    if not cbhtbm:
        return Response(content="", media_type="text/html")
    contract = db.get(Cbht, cbhtbm)
    rendered = contract_template_service.render_survey_contract(
        db, cbhtbm=cbhtbm, batch_id=data_batch_id, cbfbm=cbfbm,
        parcels_by_contractor=bool(contract and contract.contract_source == CONTRACT_SOURCE_GENERATED),
    )
    return Response(content=rendered, media_type="text/html; charset=utf-8")


def _prepare_contract_docx_html(html_text: str) -> str:
    """Word 导出用的 HTML 预处理：示意图页整页渲染成 PNG 内嵌，正文原样转写。

    示意图的地图是浏览器端 JS 读 ``data-plots`` 现场画的 SVG，``html_docx``
    无法转写 SVG。这里按打印版式用 Pillow 把每个 ``.sketch-page`` 复刻成
    横版 A4 整页 PNG，替换为 ``<section class="page landscape">`` 内嵌图片页
    （``html_docx`` 支持 data URI 图片）。单个页面渲染失败时退回整页摘除，
    绝不让 Word 导出中断。
    """
    from lxml import html as lxml_html

    document = lxml_html.fromstring(html_text)
    sketch_pages = document.xpath(
        "//*[contains(concat(' ', normalize-space(@class), ' '), ' sketch-page ')]"
    )
    if sketch_pages:
        try:
            from app.services import sketch_png

            pages = sketch_png.parse_sketch_sections(html_text)
            for element, page in zip(sketch_pages, pages):
                try:
                    png = sketch_png.render_sketch_page_png(page)
                except Exception:
                    parent = element.getparent()
                    if parent is not None:
                        parent.remove(element)
                    continue
                encoded = base64.b64encode(png).decode("ascii")
                # 整页插图：横版节（页边距 0），图略缩 1mm 防止溢出到下一页
                replacement = (
                    '<section class="page landscape" '
                    'style="width:297mm;height:210mm;padding:0;">'
                    f'<img src="data:image/png;base64,{encoded}" '
                    'style="width:296mm;height:209mm" alt="承包地块示意图"/>'
                    "</section>"
                )
                fragment = lxml_html.fragment_fromstring(replacement)
                parent = element.getparent()
                if parent is not None:
                    element.addnext(fragment)
                    parent.remove(element)
        except Exception:
            # 渲染链路整体不可用（如 Pillow 缺失）：退回旧行为——整页摘除
            for element in document.xpath(
                "//*[contains(concat(' ', normalize-space(@class), ' '), ' sketch-page ')]"
            ):
                parent = element.getparent()
                if parent is not None:
                    parent.remove(element)
    for element in document.xpath("//script"):
        parent = element.getparent()
        if parent is not None:
            parent.remove(element)
    return lxml_html.tostring(document, encoding="unicode")


@router.post("/batches/{batch_id}/results/{contractor_uid}/contract/export-docx")
def export_survey_contract_docx(
    batch_id: int,
    contractor_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """导出该承包方的现行延包合同 Word（同一 HTML 母版转写 docx）。

    ⚠️ 只导出**本平台生成的延包合同**（``contract_source=generated``、现行）。
    库里可能存在导入的「现行合同」（二轮承包合同被标 active），它不算
    「已生成合同」——没有现行延包合同时返回 404，批量导出前端据此逐户提示。
    """
    from app.services import html_docx

    result = survey_service.get_result(db, batch_id, contractor_uid, current_user)
    generated_rows = db.scalars(
        sa_select(Cbht)
        .where(
            Cbht.survey_batch_id == batch_id,
            Cbht.contractor_uid == contractor_uid,
            Cbht.contract_source == CONTRACT_SOURCE_GENERATED,
        )
        .execution_options(skip_tenant_scope=True)
    ).all()
    active_rows = [row for row in generated_rows if row.contract_status == CONTRACT_STATUS_ACTIVE]
    if not active_rows:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="该承包户尚未生成延包合同",
        )
    # 现行有多条时取最近生成的一条（与批次总览「现行优先、其次最新」口径一致）
    contract = max(
        active_rows,
        key=lambda row: row.generated_at or datetime.min.replace(tzinfo=timezone.utc),
    )
    cbfbm = result.get("code", "")
    data_batch_id = result.get("batchId") or batch_id
    rendered = contract_template_service.render_survey_contract(
        db, cbhtbm=contract.cbhtbm, batch_id=data_batch_id, cbfbm=cbfbm,
        parcels_by_contractor=True,
    )
    name = result.get("name") or result.get("code") or "承包户"
    filename = f"{name}农村土地（耕地）承包合同.docx"
    return Response(
        content=html_docx.build_docx(_prepare_contract_docx_html(rendered)),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.get("/batches/{batch_id}/contract-overview", response_model=ApiResponse[dict])
def list_batch_contract_overview(
    batch_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=500),
    keyword: str | None = None,
    region_code: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """承包合同管理：批次内各承包户的合同关键信息列表（分页）。

    行口径与任务列表一致（批次基线 + 数据权限 + 区域/关键词过滤，排除已注销户）；
    每行附带该户现行延包合同（无则回退上次承包合同编码）与 ``canSign``。
    """
    return {
        "data": survey_service.list_batch_contract_overview(
            db, batch_id,
            page=page, page_size=page_size, keyword=keyword,
            region_code=region_code, current_user=current_user,
        )
    }


# ── 登记（延包）申请书：集体 / 单户（承包合同管理页，复刻 CS 版申请书） ──

@router.get("/batches/{batch_id}/collective-application")
def print_collective_application(
    batch_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """打印《农村土地承包经营权证（家庭承包方式）申请书》—— 集体口径（按批次）。"""
    from app.models.survey import SurveyBatch
    from app.services.data_access_service import data_access_service

    batch = db.get(SurveyBatch, batch_id)
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="调查批次不存在")
    data_access_service.ensure_code_in_scope(current_user, batch.region_code, detail="survey batch out of scope")
    html = contract_template_service.render_collective_application(db, batch_id=batch_id)
    return Response(content=html, media_type="text/html; charset=utf-8")


@router.post("/batches/{batch_id}/collective-application/export-docx")
def export_collective_application_docx(
    batch_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """导出《集体登记申请书》Word（同一 HTML 母版转写 docx）。"""
    from app.models.survey import SurveyBatch
    from app.services.data_access_service import data_access_service
    from app.services import html_docx

    batch = db.get(SurveyBatch, batch_id)
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="调查批次不存在")
    data_access_service.ensure_code_in_scope(current_user, batch.region_code, detail="survey batch out of scope")

    html = contract_template_service.render_collective_application(db, batch_id=batch_id)
    region_tail = "".join((batch.region_name or "").replace("、", "/").split("/")[-3:])
    filename = f"{region_tail}农村土地承包经营权集体登记申请书.docx"
    return Response(
        content=html_docx.build_docx(html),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.get("/batches/{batch_id}/results/{contractor_uid}/household-application")
def print_household_application(
    batch_id: int,
    contractor_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """打印《第二轮土地承包到期后再延长三十年登记申请表》—— 单户口径。"""
    result = survey_service.get_result(db, batch_id, contractor_uid, current_user)
    html = contract_template_service.render_household_application(
        db, batch_id=batch_id, contractor_uid=contractor_uid,
    )
    _ = result  # get_result 已完成批次归属 + 区域权限校验
    return Response(content=html, media_type="text/html; charset=utf-8")


@router.post("/batches/{batch_id}/results/{contractor_uid}/household-application/export-docx")
def export_household_application_docx(
    batch_id: int,
    contractor_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """导出《单户登记申请书》Word（同一 HTML 母版转写 docx）。"""
    from app.services import html_docx

    result = survey_service.get_result(db, batch_id, contractor_uid, current_user)
    html = contract_template_service.render_household_application(
        db, batch_id=batch_id, contractor_uid=contractor_uid,
    )
    name = result.get("name") or result.get("code") or "承包户"
    filename = f"{name}农村土地承包经营权单户登记申请书.docx"
    return Response(
        content=html_docx.build_docx(html),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.get("/batches/{batch_id}/results/{contractor_uid}/contracts", response_model=ApiResponse[dict])
def list_survey_contracts(
    batch_id: int,
    contractor_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """该承包方的全部合同：现行延包合同 + 历史合同 + 上次承包合同。

    ``defaultTermStart`` 是生成延包合同时「承包期限起」的默认值
    （上次合同到期时间；没有上次合同则为 null）。
    """
    return {"data": survey_service.list_survey_contracts(db, batch_id, contractor_uid, current_user)}


@router.get(
    "/batches/{batch_id}/results/{contractor_uid}/contracts/{cbhtbm}",
    response_model=ApiResponse[dict],
)
def get_survey_contract_detail(
    batch_id: int,
    contractor_uid: str,
    cbhtbm: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """指定合同的明细与渲染 HTML（历史合同照样可查看）。"""
    return {
        "data": survey_service.get_survey_contract_detail(db, batch_id, contractor_uid, cbhtbm, current_user)
    }


@router.post(
    "/batches/{batch_id}/results/{contractor_uid}/contract/generate",
    response_model=ApiResponse[dict],
    status_code=status.HTTP_201_CREATED,
)
def generate_survey_contract(
    batch_id: int,
    contractor_uid: str,
    payload: SurveyContractGenerate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """按新的调查信息生成延包合同，并把上次合同置为历史状态。"""
    return {
        "data": survey_service.generate_extension_contract(
            db, batch_id, contractor_uid, payload.model_dump(), current_user,
        )
    }


# ── 调查操作 ──────────────────────────────────────────

@router.post("/batches/{batch_id}/results/{contractor_uid}/change-head", response_model=ApiResponse[SurveyContractorRead])
def change_household_head(
    batch_id: int,
    contractor_uid: str,
    payload: SurveyChangeHeadRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    # Change household head.
    """变更户主。"""
    return {
        "data": survey_service.change_household_head(
            db, batch_id, contractor_uid,
            payload.newHeadMemberUid, payload.reason, current_user,
        )
    }


@router.post("/batches/{batch_id}/results/{contractor_uid}/maintain-members", response_model=ApiResponse[SurveyContractorRead])
def maintain_survey_members(
    batch_id: int,
    contractor_uid: str,
    payload: SurveyMaintainMembersRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    # Maintain household members in bulk.
    """维护家庭成员（增删改）。"""
    return {
        "data": survey_service.maintain_members(
            db, batch_id, contractor_uid,
            [m.model_dump() for m in payload.membersToAdd],
            [m.model_dump() for m in payload.membersToUpdate],
            [m if isinstance(m, str) else m.model_dump() for m in payload.membersToDelete],
            payload.reason,
            current_user,
        )
    }


@router.post("/batches/{batch_id}/results/{contractor_uid}/deregister", response_model=ApiResponse[dict])
def deregister_contractor(
    batch_id: int,
    contractor_uid: str,
    payload: SurveyDeregisterRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    # Cancel a contractor result while keeping the base snapshot.
    """注销承包方（有未撤回互换/划转时被拦截）。"""
    return {
        "data": survey_service.deregister_contractor(
            db, batch_id, contractor_uid, payload.reason, current_user,
        )
    }


@router.post("/batches/{batch_id}/results/{contractor_uid}/rollback-deregister", response_model=ApiResponse[SurveyContractorRead])
def rollback_deregister_contractor(
    batch_id: int,
    contractor_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """撤回承包方注销。"""
    return {
        "data": survey_service.rollback_deregistered_contractor(
            db,
            batch_id,
            contractor_uid,
            current_user,
        )
    }


@router.post("/batches/{batch_id}/results/{contractor_uid}/add-parcel", response_model=ApiResponse[dict])
def add_parcel(
    batch_id: int,
    contractor_uid: str,
    payload: SurveyAddParcelRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    # Add a parcel result and relation.
    """新增地块。"""
    return {
        "data": survey_service.add_parcel(
            db, batch_id, contractor_uid, payload.model_dump(), current_user,
        )
    }


@router.post("/batches/{batch_id}/results/{contractor_uid}/attach-parcels", response_model=ApiResponse[dict])
def attach_orphan_parcels(
    batch_id: int,
    contractor_uid: str,
    payload: SurveyAttachParcelsRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    # 把未挂接任何承包户的地块挂到指定承包户名下（补关系行，不新增地块）。
    """把无主地块挂到当前承包方。"""
    return {
        "data": survey_service.attach_orphan_parcels(
            db, batch_id, contractor_uid, payload.model_dump(), current_user,
        )
    }


@router.post("/batches/{batch_id}/results/{contractor_uid}/split-parcel", response_model=ApiResponse[dict])
def split_survey_parcel(
    batch_id: int,
    contractor_uid: str,
    payload: SurveySplitParcelRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    # Split a parcel result.
    """切割地块（一分为多）。"""
    return {
        "data": survey_service.split_parcel(
            db, batch_id, contractor_uid, payload.model_dump(), current_user,
        )
    }


@router.post("/batches/{batch_id}/results/{contractor_uid}/swap-parcels", response_model=ApiResponse[dict])
def swap_survey_parcels(
    batch_id: int,
    contractor_uid: str,
    payload: SurveySwapParcelsRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    # Exchange parcel ownership between two contractors.
    """地块互换：同村组两户交换地块归属。"""
    return {
        "data": survey_service.swap_parcels(
            db, batch_id, contractor_uid, payload.model_dump(), current_user,
        )
    }


@router.post("/batches/{batch_id}/results/{contractor_uid}/swap-parcels/{change_id}/rollback", response_model=ApiResponse[dict])
def rollback_survey_swap_parcels(
    batch_id: int,
    contractor_uid: str,
    change_id: int,
    payload: SurveyRollbackSwapParcelsRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """撤回已保存互换（已禁用即时撤回，改为加入待保存统一提交）。"""
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="已禁用即时撤回互换，请在调查录入页面加入待保存后统一保存",
    )


@router.post("/batches/{batch_id}/results/{contractor_uid}/transfer-parcels", response_model=ApiResponse[dict])
def transfer_survey_parcels(
    batch_id: int,
    contractor_uid: str,
    payload: SurveyTransferParcelsRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    # Transfer parcels from this contractor to another one in the same group.
    """地块划转：把地块划给同组另一户。"""
    return {
        "data": survey_service.transfer_parcels(
            db, batch_id, contractor_uid, payload.model_dump(), current_user,
        )
    }


@router.post("/batches/{batch_id}/results/{contractor_uid}/transfer-parcels/{change_id}/rollback", response_model=ApiResponse[dict])
def rollback_survey_transfer_parcels(
    batch_id: int,
    contractor_uid: str,
    change_id: int,
    payload: SurveyRollbackTransferParcelsRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """撤回已保存划转（已禁用即时撤回，改为加入待保存统一提交）。"""
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="已禁用即时撤回划转，请在调查录入页面加入待保存后统一保存",
    )


@router.post("/batches/{batch_id}/results/{contractor_uid}/remove-parcel", response_model=ApiResponse[dict])
def remove_survey_parcel(
    batch_id: int,
    contractor_uid: str,
    payload: SurveyRemoveParcelRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    # Remove a parcel from the contractor.
    """移除地块。"""
    return {
        "data": survey_service.remove_parcel(
            db, batch_id, contractor_uid, payload.model_dump(), current_user,
        )
    }


@router.post("/batches/{batch_id}/results/{contractor_uid}/split-household", response_model=ApiResponse[dict])
def split_household(
    batch_id: int,
    contractor_uid: str,
    payload: SurveySplitHouseholdRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    # Split one contractor into a new contractor.
    """分户：原户注销并拆出新户。"""
    return {
        "data": survey_service.split_household(
            db, batch_id, contractor_uid, payload.model_dump(), current_user,
        )
    }


@router.post("/batches/{batch_id}/results/{contractor_uid}/split-household/rollback", response_model=ApiResponse[dict])
def rollback_split_household(
    batch_id: int,
    contractor_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """撤回分户。"""
    return {"data": survey_service.rollback_split_household(db, batch_id, contractor_uid, current_user)}


@router.post("/batches/{batch_id}/results/{contractor_uid}/merge-household", response_model=ApiResponse[dict])
def merge_household(
    batch_id: int,
    contractor_uid: str,
    payload: SurveyMergeHouseholdRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    # Merge two or more existing contractors into a newly created contractor.
    """合户：多户合并为一个新户。"""
    return {
        "data": survey_service.merge_household(
            db, batch_id, contractor_uid, payload.model_dump(), current_user,
        )
    }


@router.post("/batches/{batch_id}/results/{contractor_uid}/merge-household/rollback", response_model=ApiResponse[dict])
def rollback_merge_household(
    batch_id: int,
    contractor_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """撤回合户。"""
    return {"data": survey_service.rollback_merge_household(db, batch_id, contractor_uid, current_user)}


@router.post("/batches/{batch_id}/finish", response_model=ApiResponse[SurveyBatchRead])
def finish_survey_batch(
    batch_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """结束调查批次（收尾入库）。"""
    return {"data": survey_service.finish_batch(db, batch_id, current_user)}


# ── 数据质检（迁移自原延包工具「检查数据库数据」）──────────────────


@router.post("/batches/{batch_id}/quality-checks", response_model=ApiResponse[dict])
def start_survey_quality_check(
    batch_id: int,
    payload: SurveyQualityCheckStart,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """启动批次数据质检任务。"""
    batch = survey_service._ensure_batch(db, batch_id)
    from app.services.data_access_service import data_access_service

    data_access_service.ensure_region_filter_in_scope(
        current_user, batch.region_code, detail="当前批次区域不在质检范围内"
    )
    from app.services.survey import quality_check

    job = quality_check.start_quality_check_job(batch_id, current_user.id, payload.items)
    return {"data": {"jobId": job["id"], "runId": job["runId"]}}


@router.get("/batches/{batch_id}/quality-checks/jobs/{job_id}", response_model=ApiResponse[dict])
def get_survey_quality_check_job(
    batch_id: int,
    job_id: str,
    current_user: User = Depends(require_permission("contractors.view")),
):
    """查询批次质检任务状态。"""
    from app.services.survey import quality_check

    job = quality_check.get_job(job_id)
    if job is None or job["batchId"] != batch_id:
        raise HTTPException(status_code=404, detail="质检任务不存在或已过期")
    return {"data": quality_check.job_public_view(job)}


@router.get("/batches/{batch_id}/quality-checks/runs", response_model=ApiResponse[dict])
def list_survey_quality_check_runs(
    batch_id: int,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100, alias="pageSize"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """查询批次质检运行历史。"""
    batch = survey_service._ensure_batch(db, batch_id)
    from app.services.data_access_service import data_access_service

    data_access_service.ensure_region_filter_in_scope(
        current_user, batch.region_code, detail="当前批次区域不在质检范围内"
    )
    from app.services.survey import quality_check

    return {"data": quality_check.list_runs(db, batch_id, page, page_size)}


@router.get("/batches/{batch_id}/quality-checks/runs/{run_id}/records", response_model=ApiResponse[dict])
def list_survey_quality_check_records(
    batch_id: int,
    run_id: str,
    severity: str | None = Query(default=None),
    check_item: str | None = Query(default=None, alias="checkItem"),
    keyword: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200, alias="pageSize"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """查询质检运行的问题记录明细。"""
    batch = survey_service._ensure_batch(db, batch_id)
    from app.services.data_access_service import data_access_service

    data_access_service.ensure_region_filter_in_scope(
        current_user, batch.region_code, detail="当前批次区域不在质检范围内"
    )
    from app.services.survey import quality_check

    return {
        "data": quality_check.list_records(
            db, batch_id, run_id, severity=severity, check_item=check_item,
            keyword=keyword, page=page, page_size=page_size,
        )
    }


@router.get("/batches/{batch_id}/quality-checks/runs/{run_id}/records/export")
def export_survey_quality_check_records(
    batch_id: int,
    run_id: str,
    severity: str | None = Query(default=None),
    check_item: str | None = Query(default=None, alias="checkItem"),
    keyword: str | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """导出一次质检运行的问题明细为 Excel（.xls），筛选条件与明细查询一致。"""
    from urllib.parse import quote

    batch = survey_service._ensure_batch(db, batch_id)
    from app.services.data_access_service import data_access_service

    data_access_service.ensure_region_filter_in_scope(
        current_user, batch.region_code, detail="当前批次区域不在质检范围内"
    )
    from app.services.survey import quality_check

    filename, content = quality_check.build_records_export(
        db, batch_id, run_id, severity=severity, check_item=check_item, keyword=keyword,
    )
    return Response(
        content=content,
        media_type="application/vnd.ms-excel",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
        },
    )


# ── 批量创建地块（大地块分割 → 多户挂接） ─────────────────────────


@router.post("/batches/{batch_id}/batch-split/preview", response_model=ApiResponse[dict])
def preview_batch_split_parcels(
    batch_id: int,
    payload: SurveyBatchSplitRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """批量创建地块预览：大地块多刀切割 + 压盖/面积勾稽校验（不入库）。"""
    return {
        "data": survey_service.preview_batch_split(
            db, batch_id, payload.model_dump(), current_user,
        )
    }


@router.post("/batches/{batch_id}/batch-split", response_model=ApiResponse[dict])
def commit_batch_split_parcels(
    batch_id: int,
    payload: SurveyBatchSplitRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """批量创建地块提交：单事务内逐户创建地块+图形+挂接关系+变更记录。"""
    return {
        "data": survey_service.commit_batch_split(
            db, batch_id, payload.model_dump(), current_user,
        )
    }


@router.post("/batches/{batch_id}/batch-split/allocation-preview")
async def preview_batch_split_allocation_xls(
    batch_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """预览农户分配 .xls 导入内容（证件号/姓名匹配批次承包户，不入库）。"""
    content = await file.read()
    return {
        "data": survey_service.preview_batch_allocation_xls(
            db, batch_id, current_user, content,
        )
    }
