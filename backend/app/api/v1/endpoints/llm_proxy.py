"""LLM 配置与代理：前端 AI 助手（页内 PageAgent）的后端支撑。

接口一览：
- GET  /config            探测助手可用性（所有登录用户）；平台管理员额外返回完整配置（key 打码）。
- PUT  /config            平台管理员保存配置 → 落 system_config 表，运行时生效、免重启。
- POST /test              平台管理员连通性测试；保存前即可用（试填参数直接测）。
- POST /chat/completions  OpenAI 兼容原样透传（PageAgent 的 LLM 请求通道）。

配置来源与优先级：system_config 表 > backend/.env（settings.llm_* 兜底，保持已部署环境可用）。
⛔ API key 只存服务端（DB / .env），任何接口都不回显明文——/config 只回打码形态。

注意：POST /chat/completions 的响应是 OpenAI 原始格式**原样透传**，不包 {"data": ...}
信封——PageAgent 的 LLM 客户端按 OpenAI 协议解析（本模块是全项目唯一的例外）；
其余管理接口统一包信封。
"""

import logging
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db, require_platform_admin
from app.core.config import settings
from app.models.user import User
from app.schemas.response import ApiResponse

router = APIRouter()

logger = logging.getLogger("llm_proxy")

# LLM 推理可能远超常规接口耗时（长任务多轮 tool call），放宽超时。
_TIMEOUT = httpx.Timeout(120.0, connect=10.0)
_TEST_TIMEOUT = httpx.Timeout(30.0, connect=10.0)

#: system_config 表里的配置键
_KEY_BASE_URL = "llm_base_url"
_KEY_API_KEY = "llm_api_key"
_KEY_MODEL = "llm_model"
_KEY_DISPLAY_NAME = "llm_display_name"


class LlmConfigWrite(BaseModel):
    base_url: str = ""
    api_key: str = ""  # 空 = 保持已保存的 key 不变（key 不回显，前端没法原样传回）
    model: str = ""
    display_name: str = ""  # 助手面板展示名；空 = 回退显示模型名。可随时清空重写


class LlmModelsRequest(BaseModel):
    base_url: str = ""
    api_key: str = ""  # 空 = 用已保存的 key


class LlmConfigDetail(BaseModel):
    enabled: bool
    model: str
    display_name: str | None = None
    base_url: str | None = None
    api_key_masked: str | None = None
    source: str | None = None  # db / env / none


class LlmTestResult(BaseModel):
    ok: bool
    latency_ms: int | None = None
    reply: str | None = None
    error: str | None = None


def _read_llm_config(db: Session) -> dict:
    """生效配置 = system_config 表非空值 > .env 兜底。返回 {base_url, api_key, model, display_name, source}。"""
    rows = db.execute(
        text("SELECT key, value FROM system_config WHERE key IN (:b, :k, :m, :d)"),
        {"b": _KEY_BASE_URL, "k": _KEY_API_KEY, "m": _KEY_MODEL, "d": _KEY_DISPLAY_NAME},
    ).fetchall()
    stored = {key: str(value).strip() for key, value in rows}

    base_url = stored.get(_KEY_BASE_URL) or settings.llm_base_url
    api_key = stored.get(_KEY_API_KEY) or settings.llm_api_key
    model = stored.get(_KEY_MODEL) or settings.llm_model

    source = "none"
    if any(stored.get(key) for key in (_KEY_BASE_URL, _KEY_API_KEY, _KEY_MODEL, _KEY_DISPLAY_NAME)):
        source = "db"
    elif settings.llm_base_url or settings.llm_api_key:
        source = "env"

    return {
        "base_url": base_url,
        "api_key": api_key,
        "model": model,
        "display_name": stored.get(_KEY_DISPLAY_NAME) or "",
        "source": source,
    }


# 公开别名：编排入口（copilot.py）复用同一套配置解析，避免复制口径
read_llm_config = _read_llm_config


def _mask_key(key: str) -> str | None:
    if not key:
        return None
    if len(key) <= 8:
        return key[:2] + "****"
    return f"{key[:4]}****{key[-4:]}"


def _upsert(db: Session, key: str, value: str, remark: str) -> None:
    db.execute(
        text(
            "INSERT INTO system_config (key, value, remark) VALUES (:key, :value, :remark) "
            "ON CONFLICT (key) DO UPDATE SET value = :value, remark = :remark, updated_at = NOW()"
        ),
        {"key": key, "value": value, "remark": remark},
    )


def _validate_base_url(base_url: str) -> str:
    base_url = (base_url or "").strip().rstrip("/")
    if base_url and not base_url.lower().startswith(("http://", "https://")):
        raise HTTPException(status_code=422, detail="服务地址必须以 http:// 或 https:// 开头")
    return base_url


def _resolve_base(base_url: str) -> str:
    """从服务地址提取「根」：容忍部署人把完整 endpoint（.../v1/chat/completions）当地址填。"""
    base = base_url.rstrip("/")
    if base.endswith("/chat/completions"):
        base = base[: -len("/chat/completions")]
    return base.rstrip("/")


def _resolve_endpoint(base_url: str) -> str:
    return f"{_resolve_base(base_url)}/chat/completions"


@router.get("/config", response_model=ApiResponse[LlmConfigDetail])
def get_llm_config(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """探测 AI 助手是否可用。普通用户只回 enabled/model；管理员回完整配置（key 打码）。"""
    config = _read_llm_config(db)
    enabled = bool(config["base_url"] and config["api_key"])

    is_admin = current_user.role.code == "platform_admin"
    detail = LlmConfigDetail(
        enabled=enabled,
        model=config["model"] if enabled else "",
        # 展示名对所有用户可见（助手面板头部芯片要用）；其余明细仅管理员
        display_name=config["display_name"] or None,
        source=config["source"],
    )
    if is_admin:
        detail.base_url = config["base_url"] or None
        detail.api_key_masked = _mask_key(config["api_key"])
    return {"data": detail}


@router.put("/config", response_model=ApiResponse[LlmConfigDetail])
def save_llm_config(
    payload: LlmConfigWrite,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_platform_admin),
):
    """保存 LLM 配置（system_config 表，运行时生效）。api_key 留空 = 保持原值。"""
    base_url = _validate_base_url(payload.base_url)
    model = payload.model.strip()

    if base_url:
        _upsert(db, _KEY_BASE_URL, base_url, "AI 助手 LLM 服务地址（OpenAI 兼容）")
    if model:
        _upsert(db, _KEY_MODEL, model, "AI 助手 LLM 模型名")
    if payload.api_key.strip():
        _upsert(db, _KEY_API_KEY, payload.api_key.strip(), "AI 助手 LLM API key（服务端保密，不回显）")
    # 展示名可空（空 = 回退显示模型名），所以无条件写入（支持清空）
    _upsert(db, _KEY_DISPLAY_NAME, payload.display_name.strip(), "AI 助手面板展示名（空 = 显示模型名）")
    db.commit()

    # 复用 GET 逻辑回读一次，返回保存后的生效状态
    return get_llm_config(db=db, current_user=current_user)


@router.post("/test", response_model=ApiResponse[LlmTestResult])
def test_llm_config(
    payload: LlmConfigWrite,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_platform_admin),
):
    """连通性测试：试填参数优先，留空用已保存配置。保存前即可测。"""
    stored = _read_llm_config(db)
    base_url = _validate_base_url(payload.base_url) or stored["base_url"]
    api_key = payload.api_key.strip() or stored["api_key"]
    model = payload.model.strip() or stored["model"] or "qwen-plus"

    if not base_url or not api_key:
        return {"data": LlmTestResult(ok=False, error="服务地址或 API key 未配置")}

    body = {
        "model": model,
        "messages": [{"role": "user", "content": "回复 OK 两个字母即可"}],
        "max_tokens": 8,
        "stream": False,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    started = time.monotonic()
    try:
        with httpx.Client(timeout=_TEST_TIMEOUT) as client:
            upstream = client.post(_resolve_endpoint(base_url), json=body, headers=headers)
    except httpx.HTTPError as exc:
        return {"data": LlmTestResult(ok=False, error=f"连接失败：{exc}")}

    latency_ms = int((time.monotonic() - started) * 1000)
    if upstream.status_code != 200:
        detail = str(upstream.text)[:300]
        return {
            "data": LlmTestResult(ok=False, latency_ms=latency_ms, error=f"HTTP {upstream.status_code}：{detail}")
        }

    try:
        payload_json = upstream.json()
        reply = payload_json["choices"][0]["message"]["content"]
    except Exception:
        return {
            "data": LlmTestResult(
                ok=False,
                latency_ms=latency_ms,
                error="上游响应不是标准 OpenAI 格式（缺少 choices[0].message.content）",
            )
        }

    return {"data": LlmTestResult(ok=True, latency_ms=latency_ms, reply=reply)}


@router.post("/models", response_model=ApiResponse[list[str]])
def list_llm_models(
    payload: LlmModelsRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_platform_admin),
):
    """拉取上游可用模型清单（OpenAI 兼容 GET {base_url}/models）。

    试填参数优先，留空用已保存配置——设置界面里改完地址、还没保存就能拉列表。
    DashScope compatible-mode / vLLM / Ollama 的 OpenAI 兼容层都支持 /models。
    """
    stored = _read_llm_config(db)
    base_url = _validate_base_url(payload.base_url) or stored["base_url"]
    api_key = payload.api_key.strip() or stored["api_key"]

    if not base_url:
        raise HTTPException(status_code=422, detail="请先填写服务地址")
    if not api_key:
        raise HTTPException(status_code=422, detail="请先填写 API key（或已保存过 key）")

    url = f"{_resolve_base(base_url)}/models"
    headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}

    try:
        with httpx.Client(timeout=_TEST_TIMEOUT) as client:
            upstream = client.get(url, headers=headers)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"连接失败：{exc}") from exc

    if upstream.status_code != 200:
        raise HTTPException(
            status_code=502,
            detail=f"上游返回 HTTP {upstream.status_code}：{str(upstream.text)[:200]}",
        )

    try:
        body = upstream.json()
        # OpenAI 格式 {"data": [{"id": "qwen-plus", ...}, ...]}; 个别实现直接给数组
        items = body["data"] if isinstance(body, dict) else body
        ids = sorted({str(item["id"]) for item in items if isinstance(item, dict) and item.get("id")})
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=502,
            detail="上游 /models 响应不是标准 OpenAI 格式，可手动输入模型名",
        ) from exc

    return {"data": ids}


@router.post("/chat/completions")
async def chat_completions(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """OpenAI 兼容透传。请求体不动、响应体不动，只替换鉴权头。"""
    config = _read_llm_config(db)
    if not config["base_url"] or not config["api_key"]:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI 助手未配置（系统管理中未设置 LLM 服务）",
        )

    body = await request.body()
    headers = {
        "Authorization": f"Bearer {config['api_key']}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    # 记录上游耗时：排障时区分「慢在模型」还是「链路/代理问题」（2026-11-17 本地大模型推理慢实锤过）
    started = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            upstream = await client.post(_resolve_endpoint(config["base_url"]), content=body, headers=headers)
    except httpx.HTTPError as exc:
        logger.warning(
            "LLM 上游连接失败 model=%s elapsed=%.1fs error=%s", config["model"], time.monotonic() - started, exc
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"LLM 上游连接失败：{exc}",
        ) from exc

    logger.info(
        "LLM chat/completions model=%s status=%s elapsed=%.1fs",
        config["model"],
        upstream.status_code,
        time.monotonic() - started,
    )

    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        media_type=upstream.headers.get("content-type", "application/json"),
    )
