from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session
from urllib.parse import quote

from app.api.deps import get_db, require_permission
from app.models.user import User
from app.schemas.contract_template import (
    ContractTemplatePreviewRead,
    ContractTemplatePreviewRequest,
    ContractTemplateRead,
    ContractTemplateUpdate,
    PrintTemplateListItem,
    PrintTemplateOverrideDelete,
    PrintTemplateOverrideItem,
    PrintTemplateOverrideSave,
)
from app.schemas.response import ApiResponse
from app.services.contract_template_admin_service import contract_template_admin_service

router = APIRouter()

DOCX_MEDIA_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)


@router.get("", response_model=ApiResponse[list[PrintTemplateListItem]])
def list_print_templates(
    db: Session = Depends(get_db),
    _: User = Depends(require_permission("contract_templates.manage")),
):
    """打印模板母版清单（模板管理页左侧面板，含各条目区域变体数）。"""
    return {"data": contract_template_admin_service.list_print_templates(db)}


@router.get("/overrides", response_model=ApiResponse[list[PrintTemplateOverrideItem]])
def list_print_template_overrides(
    db: Session = Depends(get_db),
    _: User = Depends(require_permission("contract_templates.manage")),
):
    """全部区域变体清单。⚠️ 必须注册在 /{template_key} 之前，否则被吞。"""
    return {"data": contract_template_admin_service.list_print_template_overrides(db)}


@router.get("/contract", response_model=ApiResponse[ContractTemplateRead])
def get_contract_template(
    region_code: str | None = Query(default=None, alias="regionCode"),
    db: Session = Depends(get_db),
    _: User = Depends(require_permission("contract_templates.manage")),
):
    """获取承包合同模板内容；带 regionCode 时按「镇 → 县 → 默认」解析变体。

    ⚠️ 该精确路由注册在 /{template_key} 之前，会吞掉同路径请求 ——
    必须在这里接住 regionCode 转发区域解析（2026-12-03 修复：
    保存变体成功但管理页回读永远显示默认母版，用户误以为保存不生效）。
    """
    return {
        "data": contract_template_admin_service.get_print_template(
            "contract", db=db, region_code=region_code,
        )
    }


@router.get("/{template_key}", response_model=ApiResponse[ContractTemplateRead])
def get_print_template(
    template_key: str,
    region_code: str | None = Query(default=None, alias="regionCode"),
    db: Session = Depends(get_db),
    _: User = Depends(require_permission("contract_templates.manage")),
):
    """按模板 key 获取打印模板内容；带 regionCode 时按「镇 → 县 → 默认」解析。"""
    return {
        "data": contract_template_admin_service.get_print_template(
            template_key, db=db, region_code=region_code,
        )
    }


@router.put("/contract", response_model=ApiResponse[ContractTemplateRead])
def update_contract_template(
    payload: ContractTemplateUpdate,
    _: User = Depends(require_permission("contract_templates.manage")),
):
    """更新承包合同模板内容（默认母版文件）。"""
    return {
        "data": contract_template_admin_service.update_print_template(
            "contract", payload.content,
        )
    }


@router.put("/{template_key}", response_model=ApiResponse[ContractTemplateRead])
def update_print_template(
    template_key: str,
    payload: ContractTemplateUpdate,
    _: User = Depends(require_permission("contract_templates.manage")),
):
    """按模板 key 更新打印模板内容（默认母版文件）。"""
    return {"data": contract_template_admin_service.update_print_template(template_key, payload.content)}


@router.put("/{template_key}/override", response_model=ApiResponse[PrintTemplateOverrideItem])
def save_print_template_override(
    template_key: str,
    payload: PrintTemplateOverrideSave,
    region_code: str = Query(alias="regionCode"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contract_templates.manage")),
):
    """保存（新建/覆盖）区域变体：Jinja 语法 + 样例上下文试渲染双重校验。"""
    updated_by = getattr(current_user, "name", None) or getattr(current_user, "username", None)
    return {
        "data": contract_template_admin_service.save_print_template_override(
            db, template_key, region_code, payload.content, updated_by=updated_by,
        )
    }


@router.delete("/{template_key}/override", response_model=ApiResponse[PrintTemplateOverrideDelete])
def delete_print_template_override(
    template_key: str,
    region_code: str = Query(alias="regionCode"),
    db: Session = Depends(get_db),
    _: User = Depends(require_permission("contract_templates.manage")),
):
    """删除区域变体（该区域回落上级/默认母版）。"""
    return {
        "data": contract_template_admin_service.delete_print_template_override(
            db, template_key, region_code,
        )
    }


@router.post("/contract/preview", response_model=ApiResponse[ContractTemplatePreviewRead])
def preview_contract_template(
    payload: ContractTemplatePreviewRequest,
    _: User = Depends(require_permission("contract_templates.manage")),
):
    """用样例数据预览渲染承包合同模板（不落库）。"""
    return {"data": contract_template_admin_service.preview_print_template("contract", payload.content)}


@router.post("/{template_key}/preview", response_model=ApiResponse[ContractTemplatePreviewRead])
def preview_print_template(
    template_key: str,
    payload: ContractTemplatePreviewRequest,
    _: User = Depends(require_permission("contract_templates.manage")),
):
    """用样例数据预览渲染打印模板（不落库）。"""
    return {"data": contract_template_admin_service.preview_print_template(template_key, payload.content)}


@router.get("/{template_key}/blank-word")
def download_blank_print_template(
    template_key: str,
    region_code: str | None = Query(default=None, alias="regionCode"),
    db: Session = Depends(get_db),
    _: User = Depends(require_permission("contract_templates.manage")),
):
    """下载「无内容数据」的 Word：模板以空白上下文渲染后转写为 .docx。

    带 regionCode 时按区域变体链解析母版（给某区域出空白表用其定制版式）。
    """
    payload = contract_template_admin_service.render_blank_word(
        template_key, db=db, region_code=region_code,
    )
    meta = contract_template_admin_service.template_registry[template_key]
    filename = meta.get("blank_filename") or f"{meta['name'].removesuffix('模板')}.docx"
    return Response(
        content=payload,
        media_type=DOCX_MEDIA_TYPE,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"
        },
    )
