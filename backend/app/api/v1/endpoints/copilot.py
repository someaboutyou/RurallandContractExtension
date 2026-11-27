"""AI 助手编排入口：聊天转发 + agent 专用查询端点。

- ``POST /copilot/chat``：鉴权后把消息转发给编排服务（AgentScope sidecar），
  编排服务不可达时返回 503，前端会回退到 PageAgent 直连模式。
- ``GET /copilot/household-parcels``：按承包方编码直查承包地块明细。
  现有接口要 batch_id + contractor_uid 两段拼，agent 场景只有户编码，
  故提供本端点（权限与承包方详情同口径：require_permission + ensure_code_in_scope）。
"""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

import httpx

from app.api.deps import get_current_user, get_db, require_permission
from app.api.v1.endpoints.llm_proxy import read_llm_config
from app.core.config import settings
from app.models.survey import SurveyCbdkxxResult, SurveyDkResult
from app.models.user import User
from app.repositories.contractor_repository import contractor_repository
from app.schemas.response import ApiResponse
from app.services.data_access_service import data_access_service

router = APIRouter()

#: 聊天转发超时：本地大模型推理慢，给足余量
_CHAT_TIMEOUT = httpx.Timeout(300.0, connect=10.0)


def _build_forward(payload: dict, db: Session, current_user: User) -> dict:
    """构造转发编排服务的请求体（/chat 与 /chat/stream 共用）。"""
    message = str(payload.get("message") or "").strip()
    if not message:
        raise HTTPException(status_code=422, detail="message 不能为空")

    config = read_llm_config(db)
    if not (config["base_url"] and config["model"]):
        raise HTTPException(status_code=409, detail="AI 助手未配置 LLM，请先在助手设置里完成配置")

    return {
        "message": message,
        "history": payload.get("history") or [],
        "user_token": current_user_token(current_user),
        "backend_base": settings.backend_public_base_url,
        "llm": {
            "base_url": config["base_url"],
            "api_key": config["api_key"],
            "model": config["model"],
        },
        # 会话附件（仅名字/大小，内容不落编排层）+ 页面地图（前端 wiki 注入）
        "files": payload.get("files") or [],
        "page_hints": payload.get("page_hints") or [],
    }


@router.post("/chat", response_model=ApiResponse[dict])
async def copilot_chat(
    payload: dict,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ApiResponse[dict]:
    """转发到编排服务：由 AgentScope Agent 决定调哪些业务查询工具或申请 GUI 任务单。"""
    forward = _build_forward(payload, db, current_user)
    try:
        async with httpx.AsyncClient(timeout=_CHAT_TIMEOUT) as client:
            resp = await client.post(
                f"{settings.copilot_orchestrator_url.rstrip('/')}/chat",
                json=forward,
            )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"编排服务不可达（未启动？）：{exc}",
        ) from exc

    if resp.status_code != 200:
        detail = resp.json().get("detail", resp.text[:300]) if resp.headers.get("content-type", "").startswith("application/json") else resp.text[:300]
        raise HTTPException(status_code=resp.status_code, detail=f"编排服务错误：{detail}")

    return {"data": resp.json()}


_SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


@router.post("/chat/stream")
async def copilot_chat_stream(
    payload: dict,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> StreamingResponse:
    """SSE 中继：编排服务 /chat/stream 的透传（工具调用过程实时可见）。

    事件：{"type": "start"|"trace"|"done"|"error", ...}。鉴权与限流口径与 /chat 相同；
    编排服务不可达时在流内发一个 error 事件（HTTP 头已发出，状态码无法再改）。
    """
    forward = _build_forward(payload, db, current_user)
    url = f"{settings.copilot_orchestrator_url.rstrip('/')}/chat/stream"

    async def relay():
        try:
            async with httpx.AsyncClient(timeout=_CHAT_TIMEOUT) as client:
                async with client.stream("POST", url, json=forward) as resp:
                    if resp.status_code != 200:
                        body = (await resp.aread()).decode("utf-8", "replace")[:300]
                        yield f'data: {{"type": "error", "message": "编排服务错误 HTTP {resp.status_code}：{body}"}}\n\n'
                        return
                    async for chunk in resp.aiter_bytes():
                        yield chunk
        except httpx.HTTPError as exc:
            yield f'data: {{"type": "error", "message": "编排服务不可达（未启动？）：{exc}"}}\n\n'

    return StreamingResponse(relay(), media_type="text/event-stream", headers=_SSE_HEADERS)


def current_user_token(user: User) -> str:
    """编排服务要以"该用户"身份打回业务接口，需要这个用户的 token。

    这里直接签发一个短时 token（同一密钥体系，权限仍由被调接口完整校验），
    而不是透传前端原始 token —— 前端 token 可能是刷新后的长效态，由服务端
    重新签发可控制有效期（30 分钟）并保证与会话用户一致。
    """
    from app.core.security import create_access_token

    return create_access_token(str(user.id), expires_minutes=30)


@router.get("/household-parcels", response_model=ApiResponse[list[dict]])
def household_parcels(
    code: str = Query(..., description="承包方编码 cbfbm"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("contractors.view")),
) -> ApiResponse[list[dict]]:
    """按承包方编码查承包地块明细（agent 查询工具专用）。"""
    # 与承包方详情同口径：先过数据范围闸门
    data_access_service.ensure_code_in_scope(current_user, code, detail="承包方不在当前数据权限范围内")
    contractor = contractor_repository.get_contractor(db, code)
    if contractor is None:
        raise HTTPException(status_code=404, detail="承包方不存在")

    rows = db.scalars(
        select(SurveyCbdkxxResult).where(SurveyCbdkxxResult.cbfbm == code)
    ).all()
    dkbms = {row.dkbm for row in rows}
    dk_map = {}
    if dkbms:
        for dk in db.scalars(select(SurveyDkResult).where(SurveyDkResult.dkbm.in_(dkbms))):
            dk_map.setdefault(dk.dkbm, dk)

    parcels = []
    for row in rows:
        dk = dk_map.get(row.dkbm)
        parcels.append(
            {
                "dkbm": row.dkbm,
                "dkmc": getattr(dk, "dkmc", None),
                "dkdz": getattr(dk, "dkdz", None),
                "contract_area_mu": float(row.htmj) if row.htmj is not None else None,
                "survey_area_mu": float(row.yhtmj) if row.yhtmj is not None else None,
                "contract_no": row.cbhtbm,
                "survey_status": row.survey_status,
                "result_status": row.result_status,
            }
        )
    return {"data": parcels}
