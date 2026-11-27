"""Copilot 编排服务 —— AgentScope 2.0 ReAct Agent 的 sidecar。

职责：接收主后端转发的聊天请求 → 组装工具集 → 驱动模型推理与工具调用 →
返回 {answer, tool_trace, gui_task}。无状态、不连库、不持有密钥：
- LLM 配置由主后端解析后随请求传入；
- 业务查询带用户 JWT 打回主后端，权限口径唯一。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from agentscope.agent import Agent
from agentscope.credential import OpenAICredential
from agentscope.message import UserMsg
from agentscope.model import OpenAIChatModel
from agentscope.tool import Toolkit

from app.tools import BackendError, ToolContext, build_tools

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("orchestrator")

#: 单次问答硬上限（本地大模型很慢，给足余量但不允许无限等）
REPLY_TIMEOUT_SECONDS = float(os.environ.get("ORCHESTRATOR_REPLY_TIMEOUT", "240"))
#: Agent 一次 reply 里最多几轮"思考→行动"循环
MAX_ITERS = int(os.environ.get("ORCHESTRATOR_MAX_ITERS", "12"))

SYSTEM_PROMPT = """你是农村土地承包经营调查系统的 AI 助手（中文名"小地"），运行在服务端，
通过业务查询工具回答用户关于承包方、家庭成员、地块、合同、调查批次的问题。

## 业务逻辑（查询路由的依据）
- 承包方（户）数据是**全局数据**：按姓名/家庭成员名/证件号可直接定位（search_households），
  查户、查成员、查地块、查合同、做数据体检**都不需要批次上下文**。
- 调查批次（surveys/batches）是采集工作的组织单位：批次下才有调查任务状态、确认/跳过等。
  只有用户明确问"批次"（如"有哪些批次""某批次多少户"）才用 get_survey_batches / get_batch_stats。
- 页面上的"建库中心"是**批次口径**的人工浏览界面，"数据中心"是整库口径。
  **查具体户的信息永远不要进这两个页面，也不要为此申请 GUI 任务单**——
  页面按批次筛选，模型代查必然查不到；直接用查询工具即可。
- 判据：**问"数据是什么/对不对" → 查询工具；要求"建/传/导/改" → 申请 GUI 任务单。**
  默认不要为了"直观展示"替用户开页面——但**用户明确要求"打开页面 / 在页面上看"时必须照办**，
  此时申请 GUI 任务单且：route 用数据中心口径（/dc/contractors，无批次概念、整库范围），
  步骤 = 在筛选框填户名 → 点对应行打开户详情；**不要进按批次筛选的建库中心页面**
  （模型没有批次上下文，代查必然失败）。执行完告诉用户页面已打开到哪一步。

## 工具使用原则
1. **查询类问题一律走工具**，禁止凭空编造数据。工具返回的就是数据库真实结果。
2. 先 search_households 定位到具体的户（用户报姓名时用 name 参数；查"某人属于哪户"用 member_name），
   拿到 contractor_code 后再查详情/地块/体检。
3. 用户问"填写有没有问题 / 数据对不对"时，用 check_household_data_quality，
   它返回结构化问题清单；你的职责是把清单组织成通顺的中文结论，不要自己另立标准。
4. 数据里的代码字段（关系码、性别码等）用 get_dictionary_options 翻译后再讲给人听。
5. 回答要给出结论性总结：先一句结论，再列要点。涉及多户时逐户说清，指明是哪一户（村+姓名+编码）。
6. 数字（人数、地块数、面积）必须与工具结果一致，不得估算。

## 数据兜底（固定工具覆盖不到时）
用 search_api 按关键词发现接口（资源英文词或中文摘要词都行），再用 call_api 调用。
call_api 只放行准入策略内的只读 GET 接口：策略外路径、写接口、下载类会被拒绝，
被拒绝就放弃并如实告知，不要重试；写操作仍然走 request_gui_task。
列表接口先用小页试探（page_size=5），根据响应里的总数（total/items 之外的总数字段）
判断数据范围再决定要不要多查几页，不要一页页爬完整个列表。

## 页面操作
只有当任务无法用查询工具完成、必须在页面上操作（创建批次、上传文件、发起导出等）时，
调用 request_gui_task 申请页面任务单。生成任务单的要求：

1. route 参考下方"页面地图"选最贴近的页面。
2. **尽量给出结构化 steps**（执行器零模型调用直接执行，又快又稳）。步骤词汇表：
   - {"action": "click", "target": "<按钮/链接的可见文字>"}
   - {"action": "fill", "target": "<输入框 placeholder 或 label>", "value": "<要填的内容>"}
   - {"action": "select", "target": "<下拉的 label>", "value": "<要选中的选项文字>"}
   - {"action": "upload", "target": "<上传区文字>", "file_names": ["<附件名，来自本会话附件列表>"]}
   - {"action": "ask_user", "question": "<需要用户决定的事，附上你建议的默认值>"}
   - {"action": "wait", "ms": 1000} ／ {"action": "verify", "target": "<文字>", "expect_contains": "<期望出现>"}
3. **确认策略 = 整个任务单只确认一次**：ask_user 作为第一步（在所有操作之前），
   问题里汇总关键决定（要创建/修改什么、值是什么、指派给谁，附建议默认值）。用户确认后，
   中段所有步骤（含保存/提交）**自动执行，不要再插任何 ask_user**；
   仅「删除/撤回」等破坏性动作可在对应步骤前单独再确认一次。
4. 用户上传了文件时（见下方附件列表），upload 步骤的 file_names 必须用附件原名，不要编造文件名。
5. 仍然要写 instruction（中文，完整步骤）：它是执行器失败时 LLM 兜底执行的上文，两边要一致。
6. 登记后用一两句话告诉用户准备做什么；计划细节由第一步的确认弹窗展示给用户，
   不要在回复里复述完整步骤清单（冗余）。
7. 收到「GUI 任务单执行失败反馈」时：按错误信息和已成功步骤修正 steps，
   重新调用 request_gui_task 只下发剩余步骤（不要重复已完成动作、不要重来整个任务）。

## 回复格式
- 用简体中文，简洁、分点；不要输出 markdown 表格以外的复杂格式。
- 若工具调用失败（权限不足等），如实告知用户原因，不要重试超过 2 次。

{page_hints_section}{files_section}"""

app = FastAPI(title="RuralLand Copilot Orchestrator", docs_url=None, redoc_url=None)


class ChatRequest(BaseModel):
    message: str
    history: list[dict[str, str]] = Field(default_factory=list)  # [{role, content}]，最多取最近 8 条
    user_token: str
    backend_base: str  # 主后端基址，如 http://127.0.0.1:8000
    llm: dict[str, str]  # {base_url, api_key, model}
    files: list[dict[str, Any]] = Field(default_factory=list)  # 会话附件 [{name, size}]
    page_hints: list[dict[str, str]] = Field(default_factory=list)  # 页面地图 [{prefix, hint}]（前端 wiki 注入）


class ChatResponse(BaseModel):
    answer: str
    tool_trace: list[dict[str, Any]] = []
    gui_task: dict[str, Any] | None = None  # steps 是 list[dict]，不能注成 dict[str, str]
    elapsed_seconds: float = 0


def _render_history(history: list[dict[str, str]]) -> str:
    lines = []
    for item in history[-8:]:
        role = "用户" if item.get("role") == "user" else "助手"
        content = (item.get("content") or "").strip()
        if content:
            lines.append(f"{role}: {content[:500]}")
    return "\n".join(lines)


def _extract_text(reply: Any) -> str:
    """从 AssistantMsg 的 content blocks 提取正文。"""
    content = getattr(reply, "content", None)
    if isinstance(content, str):
        return content
    texts: list[str] = []
    for block in content or []:
        if isinstance(block, dict):
            if block.get("type") in {"text", None} and block.get("text"):
                texts.append(block["text"])
        else:
            text = getattr(block, "text", None)
            if text:
                texts.append(text)
    return "\n".join(texts).strip()


def _render_page_hints(hints: list[dict[str, Any]]) -> str:
    """前端 wiki 注入的页面地图 → 系统提示的"页面地图"小节。"""
    if not hints:
        return ""
    lines = ["## 页面地图（route → 页面能力）"]
    for item in hints:
        prefix = (item.get("prefix") or "").strip()
        hint = (item.get("hint") or "").strip()
        if prefix and hint:
            lines.append(f"- {prefix}：{hint}")
    return "\n".join(lines) + "\n"


def _render_files(files: list[dict[str, Any]]) -> str:
    """会话附件清单 → 系统提示小节（LLM 规划 upload 步骤的依据）。"""
    if not files:
        return ""
    names = "、".join(str(f.get("name") or "?") for f in files)
    return f"## 本会话附件（用户已上传，upload 步骤可直接引用）\n{names}\n"


def _build_system_prompt(page_hints: list[dict[str, Any]], files: list[dict[str, Any]]) -> str:
    prompt = SYSTEM_PROMPT
    prompt = prompt.replace("{page_hints_section}", _render_page_hints(page_hints))
    prompt = prompt.replace("{files_section}", _render_files(files))
    return prompt


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


def _prepare_run(req: ChatRequest) -> ToolContext:
    """校验请求并建好工具上下文（/chat 与 /chat/stream 共用）。"""
    base_url = (req.llm.get("base_url") or "").strip()
    model_name = (req.llm.get("model") or "").strip()
    if not base_url or not model_name:
        raise HTTPException(status_code=400, detail="llm.base_url / llm.model 不能为空")
    return base_url, model_name


async def _run_reply(req: ChatRequest, ctx: ToolContext, base_url: str, model_name: str) -> Any:
    """建 Agent 并跑完一轮回复（阻塞到模型产出最终 reply）。"""
    toolkit = Toolkit()
    # ⛔ add_tool 是 async：不 await 的话 coroutine 不会被创建执行，工具一个都
    # 注册不进去——模型只能靠系统提示里的文字工具清单"模拟调用"（DSML 泄进
    # content），tool_calls 永远不触发（2026-11-19 E2E 实锤）。
    await toolkit.add_tool(build_tools(ctx))

    model = OpenAIChatModel(
        credential=OpenAICredential(
            api_key=(req.llm.get("api_key") or "sk-no-key-required").strip(),
            base_url=base_url,
        ),
        model=model_name,
        stream=False,  # 非流式：工具环以"轮"为单位，前端的过程可见性由 /chat/stream 的 trace 事件承担
        context_size=64000,
    )
    agent = Agent(
        name="copilot",
        system_prompt=_build_system_prompt(req.page_hints, req.files),
        model=model,
        toolkit=toolkit,
    )

    history_text = _render_history(req.history)
    content = req.message if not history_text else f"{history_text}\n\n用户: {req.message}"
    return await asyncio.wait_for(
        agent.reply(UserMsg(name="user", content=content)),
        timeout=REPLY_TIMEOUT_SECONDS,
    )


@app.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest) -> ChatResponse:
    started = time.monotonic()
    base_url, model_name = _prepare_run(req)
    ctx = ToolContext(backend_base=req.backend_base, user_token=req.user_token)
    try:
        reply = await _run_reply(req, ctx, base_url, model_name)
    except asyncio.TimeoutError as exc:
        raise HTTPException(status_code=504, detail=f"模型推理超时（>{REPLY_TIMEOUT_SECONDS:.0f}s），建议换更小的模型") from exc
    except BackendError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 —— 模型/框架侧异常原样上抛给主后端记录
        raise HTTPException(status_code=502, detail=f"编排失败：{type(exc).__name__}: {exc}") from exc

    answer = _extract_text(reply)
    if not answer:
        answer = "（模型未返回文字内容，请检查模型是否支持工具调用 / function calling）"
    elapsed = time.monotonic() - started
    model_name_log = model_name
    logger.info("chat ok model=%s elapsed=%.1fs tools=%d gui=%s", model_name_log, elapsed, len(ctx.trace), bool(ctx.gui_task))
    return ChatResponse(answer=answer, tool_trace=ctx.trace, gui_task=ctx.gui_task, elapsed_seconds=round(elapsed, 1))


def _sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@app.post("/chat/stream")
async def chat_stream(req: ChatRequest) -> StreamingResponse:
    """SSE 流式版 /chat：执行期间周期推送新增工具调用（trace 事件），结束推 done。

    事件形态：
      {"type": "trace", "items": [新 tool_trace 条目], "elapsed": 秒}
      {"type": "done", "answer": …, "tool_trace": 全量, "gui_task": …, "elapsed_seconds": …}
      {"type": "error", "message": …}
    校验失败（400）发生在流开始前，仍是标准 HTTP 错误码。
    """
    started = time.monotonic()
    base_url, model_name = _prepare_run(req)
    ctx = ToolContext(backend_base=req.backend_base, user_token=req.user_token)

    async def event_stream():
        yield _sse({"type": "start"})
        try:
            task = asyncio.ensure_future(_run_reply(req, ctx, base_url, model_name))
            sent = 0
            while not task.done():
                await asyncio.sleep(0.4)
                if len(ctx.trace) > sent:
                    yield _sse(
                        {
                            "type": "trace",
                            "items": ctx.trace[sent:],
                            "elapsed": round(time.monotonic() - started, 1),
                        }
                    )
                    sent = len(ctx.trace)
            reply = task.result()
            answer = _extract_text(reply)
            if not answer:
                answer = "（模型未返回文字内容，请检查模型是否支持工具调用 / function calling）"
            elapsed = round(time.monotonic() - started, 1)
            logger.info("chat(stream) ok model=%s elapsed=%.1fs tools=%d gui=%s", model_name, elapsed, len(ctx.trace), bool(ctx.gui_task))
            yield _sse(
                {
                    "type": "done",
                    "answer": answer,
                    "tool_trace": ctx.trace,
                    "gui_task": ctx.gui_task,
                    "elapsed_seconds": elapsed,
                }
            )
        except asyncio.CancelledError:  # 客户端断开
            raise
        except asyncio.TimeoutError:
            yield _sse({"type": "error", "message": f"模型推理超时（>{REPLY_TIMEOUT_SECONDS:.0f}s），建议换更小的模型"})
        except Exception as exc:  # noqa: BLE001 —— 已在流中，只能以 error 事件收尾
            logger.warning("chat(stream) failed: %s: %s", type(exc).__name__, exc)
            yield _sse({"type": "error", "message": f"{type(exc).__name__}: {exc}"})

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _setup_log_file() -> None:
    """有 runtime/logs 目录就落一份文件日志（打包布局下可能不存在，忽略）。"""
    log_dir = Path(__file__).resolve().parents[2] / "runtime" / "logs"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(log_dir / "orchestrator.log", encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logging.getLogger().addHandler(handler)
    except OSError:
        pass


_setup_log_file()
