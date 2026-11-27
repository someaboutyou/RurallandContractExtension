import logging

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_permission
from app.models.data_import import DataImportBatch
from app.models.user import User
from app.schemas.data_import import (
    DataImportBatchCreate,
    DataImportBatchRead,
    DataImportJobRead,
    DataImportProgressRead,
    DataImportRowRead,
    DataImportRowReimport,
    DataImportRowsBatchReimport,
    DataImportConfirmRequest,
)
from app.schemas.pagination import PageResponse
from app.schemas.response import ApiResponse
from app.services.data_import_progress import data_import_progress
from app.services.data_import_service import data_import_service

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("", response_model=ApiResponse[PageResponse[DataImportBatchRead]])
def list_import_batches(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    keyword: str | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    return {"data": data_import_service.list_batches(db, page=page, page_size=page_size, keyword=keyword, current_user=current_user)}


@router.post("", response_model=ApiResponse[DataImportBatchRead])
def create_import_batch(
    payload: DataImportBatchCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    return {"data": data_import_service.create_batch(db, payload.model_dump(), current_user)}


@router.get("/templates/{file_type}")
def download_import_template(
    file_type: str,
    current_user: User = Depends(require_permission("contractors.view")),
):
    """下载导入模板 CSV。"""
    filename, content = data_import_service.build_template_csv(file_type)
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/templates/{file_type}/field-notes")
def download_import_template_field_notes(
    file_type: str,
    current_user: User = Depends(require_permission("contractors.view")),
):
    """下载导入模板字段填写说明 CSV。"""
    filename, content = data_import_service.build_template_notes_csv(file_type)
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/{batch_id}/files", response_model=ApiResponse[DataImportBatchRead])
async def upload_import_file(
    batch_id: int,
    file_type: str = Query(alias="fileType"),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """向导入批次上传业务 CSV 文件。"""
    return {"data": await data_import_service.upload_csv(db, batch_id, file_type, file, current_user)}


@router.post("/{batch_id}/archive", response_model=ApiResponse[DataImportBatchRead])
async def upload_import_archive(
    batch_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """向导入批次上传压缩包归档。"""
    return {"data": await data_import_service.upload_archive(db, batch_id, file, current_user)}


def _validate_archive_upload(db: Session, batch_id: int) -> DataImportBatch:
    """GDB 包 / 国标包上传共用的前置校验。

    1. 批次存在；2. 该批次无进行中的导入。二者不满足直接 409/404。
    """
    # Check 1: batch exists
    batch = db.get(DataImportBatch, batch_id)
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="导入批次不存在")

    # Check 2: active upload check
    progress = data_import_progress.get(batch_id)
    if progress and progress.get("status") in ("queued", "running", "processing", "cancel_requested"):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="该批次正在导入中，请等待完成后再上传")
    if batch.status == "processing":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="该批次正在导入中，请等待完成后再上传")
    return batch


def _collect_region_conflict_warnings(db: Session, batch: DataImportBatch) -> list[str]:
    """批次区域占用检查：只提示、不拦截（2026-11-16 按需求放开）。

    同一县下多个镇的数据可分批次导入（行级数据按权属编码落库，不互相
    覆盖）；真正会互相覆盖的是上下级区域重复导入，此处以警告文案提示
    用户自行确认。
    """
    if not batch.region_code:
        return []
    warnings: list[str] = []
    active_statuses = ("uploaded", "processing", "success", "partial_success")
    other_batches = db.scalars(
        select(DataImportBatch).where(
            DataImportBatch.id != batch.id,
            DataImportBatch.region_code.isnot(None),
            DataImportBatch.region_code != "",
            DataImportBatch.status.in_(active_statuses),
        )
    ).all()
    for other in other_batches:
        if not other.region_code:
            continue
        if other.region_code == batch.region_code:
            warnings.append(
                f"该区域已有其他导入批次「{other.import_name}」（{other.import_no}），数据将合并入库"
            )
        elif batch.region_code.startswith(other.region_code):
            warnings.append(
                f"该区域的上级区域「{other.region_name or other.region_code}」已有导入批次「{other.import_name}」，注意确认数据范围，避免重复入库"
            )
        elif other.region_code.startswith(batch.region_code):
            warnings.append(
                f"该区域的下级区域「{other.region_name or other.region_code}」已有导入批次「{other.import_name}」，导入上级区域可能与下级数据重复"
            )
    return warnings


@router.post("/{batch_id}/gdb", response_model=ApiResponse[DataImportJobRead])
async def upload_import_gdb(
    batch_id: int,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """向导入批次上传 GDB 并启动导入任务。"""
    batch = _validate_archive_upload(db, batch_id)
    warnings = _collect_region_conflict_warnings(db, batch)
    user_id = current_user.id
    try:
        return {"data": await data_import_service.start_gdb_import_job(
            db, batch_id, file, current_user, background_tasks, region_warnings=warnings,
        )}
    except Exception:
        logger.exception(
            "GDB upload endpoint failed: batch_id=%s filename=%s user_id=%s",
            batch_id,
            file.filename,
            user_id,
        )
        raise


@router.post("/{batch_id}/package", response_model=ApiResponse[DataImportJobRead])
async def upload_import_gb_package(
    batch_id: int,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """国标包上传：ZIP 内含权属数据（mdb）与矢量数据（shp）。

    标准包且无区域冲突 → queued 并后台导入；非标准包或区域占用冲突 →
    needs_confirmation（前端确认后调 confirm 接口导入，取消则不导）。
    """
    batch = _validate_archive_upload(db, batch_id)
    warnings = _collect_region_conflict_warnings(db, batch)
    user_id = current_user.id
    try:
        return {"data": await data_import_service.start_gb_import_job(
            db, batch_id, file, current_user, background_tasks, region_warnings=warnings,
        )}
    except Exception:
        logger.exception(
            "GB package upload endpoint failed: batch_id=%s filename=%s user_id=%s",
            batch_id,
            file.filename,
            user_id,
        )
        raise


@router.post("/{batch_id}/package/confirm", response_model=ApiResponse[DataImportJobRead])
def confirm_import_package(
    batch_id: int,
    payload: DataImportConfirmRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """确认后导入：区域冲突确认 / 非标准包发现清单确认（kind 区分 GDB / 国标包）。"""
    batch = _validate_archive_upload(db, batch_id)
    user_id = current_user.id
    try:
        return {"data": data_import_service.confirm_import_job(
            db, batch_id, payload.storedFile, payload.kind, current_user, background_tasks,
        )}
    except Exception:
        logger.exception(
            "Import confirm endpoint failed: batch_id=%s kind=%s stored_file=%s user_id=%s",
            batch_id,
            payload.kind,
            payload.storedFile,
            user_id,
        )
        raise


@router.get("/{batch_id}/progress", response_model=ApiResponse[DataImportProgressRead])
def get_import_progress(
    batch_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """查询导入批次进度与状态。"""
    batch = db.get(DataImportBatch, batch_id)
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="导入批次不存在")
    progress = data_import_progress.get(batch_id)
    if not progress:
        total = batch.total_count or 0
        processed = (batch.success_count or 0) + (batch.failed_count or 0)
        progress = {
            "batchId": batch.id,
            "jobId": None,
            "status": batch.status,
            "currentLayer": None,
            "totalRows": total,
            "processedRows": processed,
            "successRows": batch.success_count or 0,
            "failedRows": batch.failed_count or 0,
            "percent": round(processed * 100 / total, 2) if total else 0,
            "message": "后台导入中，可稍后刷新进度" if batch.status == "processing" else "暂无实时进度",
            "cancelRequested": data_import_progress.is_cancel_requested(batch_id),
        }
    return {"data": progress}


@router.post("/{batch_id}/cancel", response_model=ApiResponse[DataImportProgressRead])
def cancel_import(
    batch_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """取消进行中的导入批次。"""
    if db.get(DataImportBatch, batch_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="导入批次不存在")
    data_import_progress.request_cancel(batch_id)
    progress = data_import_progress.get(batch_id) or {"batchId": batch_id, "status": "cancel_requested"}
    progress["cancelRequested"] = True
    progress["message"] = "已请求取消，后台会在当前行处理后停止"
    return {"data": progress}


@router.post("/{batch_id}/rollback", response_model=ApiResponse[DataImportBatchRead])
def rollback_import(
    batch_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """回滚已导入批次的数据。"""
    return {"data": data_import_service.rollback_batch(db, batch_id, current_user)}


@router.get("/{batch_id}/rows", response_model=ApiResponse[PageResponse[DataImportRowRead]])
def list_import_rows(
    batch_id: int,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    status_filter: str | None = Query(default=None, alias="status"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """分页查询导入批次的行数据与校验状态。"""
    return {"data": data_import_service.list_rows(db, batch_id, page, page_size, status_filter)}


@router.post("/{batch_id}/rows/{row_id}/reimport", response_model=ApiResponse[DataImportRowRead])
def reimport_import_row(
    batch_id: int,
    row_id: int,
    payload: DataImportRowReimport,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """失败行人工修正后重新导入：以原行 normalized_data 为基底，payload.data 覆盖修正字段。"""
    return {"data": data_import_service.reimport_failed_row(db, batch_id, row_id, payload.data, current_user)}


@router.post("/{batch_id}/rows/reimport-batch", response_model=ApiResponse[dict])
def reimport_failed_rows_batch(
    batch_id: int,
    payload: DataImportRowsBatchReimport,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.manage")),
):
    """批量按原数据重试导入失败行（rowIds 为空 = 全部失败行），逐行独立事务。"""
    return {"data": data_import_service.reimport_failed_rows_batch(db, batch_id, payload.rowIds, current_user)}


@router.get("/{batch_id}/failed-rows.csv")
def download_failed_rows(
    batch_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
):
    """下载导入失败行 CSV。"""
    filename, content = data_import_service.build_failed_rows_csv(db, batch_id)
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
