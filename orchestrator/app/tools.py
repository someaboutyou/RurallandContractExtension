"""编排层工具集 —— 通用业务查询工具 + GUI 任务单桥接。

设计口径：
- 工具是"API 目录"的机器可读版：每个工具对应主后端的一类查询能力，
  权限不在这里判断——所有调用都带用户 JWT 打回主后端，由主后端既有
  权限体系（require_permission / 数据范围过滤）统一把关。
- **工具 docstring 的唯一事实源是 wiki/pages/api/catalog.md 的 ```tool 文档块**
  （生成到 tool_meta.generated.py，_wrap 运行时注入）。本文件里的 docstring
  只是一行摘要兜底，改工具说明请改 wiki，然后 ingest → generate → lint。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import httpx

from app.api_meta import API_META
from app.rules import check_household
from app.tool_meta import TOOL_META

#: 与户主关系字典（NY/T 2539 C.20），数据体检时翻译关系码
RELATION_DICT_TYPE = "nyt2539_c20_relation_to_head"


@dataclass
class ToolContext:
    """一次会话内工具共享的运行上下文。"""

    backend_base: str
    user_token: str
    trace: list[dict[str, Any]] = field(default_factory=list)
    gui_task: dict[str, Any] | None = None

    def record(self, tool: str, args: dict[str, Any], summary: str) -> None:
        self.trace.append({"tool": tool, "args": args, "summary": summary})


class BackendError(RuntimeError):
    """主后端调用失败（网络/权限/业务错误），原文透传给模型。"""


async def _backend_call(ctx: ToolContext, method: str, path: str, params: dict | None = None) -> Any:
    """带用户 JWT 调主后端，剥 {"data": ...} 信封后返回业务数据。"""
    url = f"{ctx.backend_base.rstrip('/')}/api/v1{path}"
    headers = {"Authorization": f"Bearer {ctx.user_token}"}
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.request(method, url, params=params, headers=headers)
    except httpx.HTTPError as exc:
        raise BackendError(f"调用业务接口失败：{exc}") from exc
    if resp.status_code == 401:
        raise BackendError("用户凭证已过期（30 分钟时限），请让用户重新发送消息后再试")
    if resp.status_code == 403:
        raise BackendError("当前用户没有该数据的访问权限（403）")
    if resp.status_code != 200:
        raise BackendError(f"业务接口返回 HTTP {resp.status_code}：{resp.text[:300]}")
    payload = resp.json()
    data = payload.get("data", payload) if isinstance(payload, dict) else payload
    return data


def _clip(value: Any, limit: int = 2000) -> str:
    """工具结果统一转 JSON 字符串，超长截断（防撑爆上下文）。"""
    text = json.dumps(value, ensure_ascii=False, default=str)
    if len(text) > limit:
        text = text[:limit] + f"…(截断，共 {len(text)} 字符)"
    return text


# ---------------------------------------------------------------- 工具实现
# docstring 一律一行摘要（完整版由 TOOL_META 注入，源在 wiki/pages/api/catalog.md）


async def search_households(
    ctx: ToolContext,
    keyword: str = "",
    name: str = "",
    member_name: str = "",
    id_no: str = "",
    address: str = "",
    page: int = 1,
) -> str:
    """按条件检索承包农户（户主）。"""

    args = {k: v for k, v in locals().items() if k != "ctx" and v not in ("", None)}
    data = await _backend_call(ctx, "GET", "/contractors", params={**args, "page_size": 10})
    items = data.get("items", []) if isinstance(data, dict) else []
    total = data.get("total", "?") if isinstance(data, dict) else "?"
    slim = [
        {
            "code": i.get("code"),
            "name": i.get("name"),
            "idNo": i.get("idNo"),
            "memberCount": i.get("memberCount"),
            "region": i.get("groupRegionName"),
            "address": i.get("address"),
        }
        for i in items
    ]
    ctx.record("search_households", args, f"命中 {total} 户，返回第 {page} 页 {len(slim)} 条")
    return f"共 {total} 户匹配：\n{_clip(slim)}"


async def get_household_detail(ctx: ToolContext, contractor_code: str) -> str:
    """查一户的完整信息：基本信息、家庭成员清单、承包合同。"""

    data = await _backend_call(ctx, "GET", f"/contractors/{contractor_code}")
    members = data.get("familyMembers") or []
    summary = f"{data.get('name')}（{contractor_code}）：家庭成员 {len(members)} 人，合同 {len(data.get('contracts') or [])} 份"
    ctx.record("get_household_detail", {"contractor_code": contractor_code}, summary)
    return f"{summary}\n成员：{_clip(members, 1500)}\n合同：{_clip(data.get('contracts') or [], 800)}"


async def get_household_parcels(ctx: ToolContext, contractor_code: str) -> str:
    """查一户的承包地块明细（地块编码/名称/合同面积等）。"""

    data = await _backend_call(ctx, "GET", "/copilot/household-parcels", params={"code": contractor_code})
    ctx.record("get_household_parcels", {"contractor_code": contractor_code}, f"地块 {len(data) if isinstance(data, list) else '?'} 块")
    return _clip(data)


async def check_household_data_quality(ctx: ToolContext, contractor_code: str) -> str:
    """对一户做"填写有没有问题"的体检（判定口径见 rules/data-quality.md）。"""

    detail = await _backend_call(ctx, "GET", f"/contractors/{contractor_code}")
    try:
        options = await _backend_call(ctx, "GET", f"/dictionaries/options/{RELATION_DICT_TYPE}")
        labels = {o.get("code") or o.get("value"): o.get("name") or o.get("label") for o in options} if isinstance(options, list) else {}
    except BackendError:
        labels = {}
    result = check_household(detail, labels)
    ctx.record(
        "check_household_data_quality",
        {"contractor_code": contractor_code},
        f"{detail.get('name')}：{'存在问题' if not result['passed'] else '未发现硬性错误'}（{len(result['issues'])} 条）",
    )
    return _clip(result)


async def get_survey_batches(ctx: ToolContext, page: int = 1) -> str:
    """列出调查批次（名称、状态、时间）。"""

    data = await _backend_call(ctx, "GET", "/surveys/batches", params={"page": page, "page_size": 10})
    ctx.record("get_survey_batches", {"page": page}, "批次列表")
    return _clip(data)


async def get_batch_stats(ctx: ToolContext, batch_id: int) -> str:
    """查一个调查批次的统计：发包方/承包方/家庭成员/地块/合同数量及进度。"""

    data = await _backend_call(ctx, "GET", f"/surveys/batches/{batch_id}/stats")
    ctx.record("get_batch_stats", {"batch_id": batch_id}, "批次统计")
    return _clip(data)


async def get_dictionary_options(ctx: ToolContext, dict_type: str) -> str:
    """查字典码表（码 → 名称），用于解读业务数据里的代码字段。"""

    data = await _backend_call(ctx, "GET", f"/dictionaries/options/{dict_type}")
    ctx.record("get_dictionary_options", {"dict_type": dict_type}, f"{len(data) if isinstance(data, list) else '?'} 条")
    return _clip(data)


async def search_api(ctx: ToolContext, keyword: str) -> str:
    """按关键词搜索可用的只读 GET 接口目录（兜底查询第一步，配合 call_api 使用）。"""

    kw = (keyword or "").strip().lower()
    if not kw:
        return "keyword 不能为空。目录按英文资源名组织（contractors / households / surveys / contracts 等）。"
    hits: list[tuple[str, dict[str, Any]]] = []
    for path in sorted(API_META):
        meta = API_META[path]
        hay = f"{path} {meta.get('summary', '')} {meta.get('tag', '')} {meta.get('tag_cn', '')}".lower()
        if kw in hay:
            hits.append((path, meta))
    if not hits:
        aliases = sorted({m.get("tag_cn") for m in API_META.values() if m.get("tag_cn")})
        prefixes = sorted({p.strip("/").split("/")[0] for p in API_META})
        return (
            f"没有匹配 {keyword!r} 的接口。可用中文资源词：{'、'.join(aliases[:12])}；"
            f"或英文前缀：{'、'.join(prefixes[:12])}。"
        )
    lines: list[str] = []
    for path, meta in hits[:20]:
        ps = ", ".join(f"{p['name']}{'*' if p['required'] else ''}" for p in meta.get("params", []))
        cn = meta.get("tag_cn") or meta.get("tag", "")
        lines.append(f"GET {path} — {cn} {meta.get('summary', '')}（参数: {ps or '无'}）")
    if len(hits) > 20:
        lines.append(f"（共 {len(hits)} 个匹配，只显示前 20，请换更精确的 keyword）")
    ctx.record("search_api", {"keyword": keyword}, f"{len(hits)} 个候选")
    return "\n".join(lines)


async def call_api(ctx: ToolContext, path: str, params: dict | None = None) -> str:
    """调用准入目录内的只读 GET 接口。"""

    raw = (path or "").strip()
    if raw.startswith("/api/v1"):
        raw = raw[len("/api/v1"):]
    raw = raw.split("?", 1)[0] or "/"
    supplied: dict[str, Any] = {k: v for k, v in (params or {}).items()}
    meta = API_META.get(raw)
    if meta is None:
        # 模型可能把路径参数值直接填进了 path（如 /exports/abc123），按形状归一反查模板并回收值
        norm = re.sub(r"/[^/]+", "/{}", raw)
        fuzzy = [p for p in API_META if re.sub(r"\{[^}]+\}", "{}", p) == norm]
        if len(fuzzy) == 1:
            tmpl = fuzzy[0]
            tsegs, rsegs = tmpl.strip("/").split("/"), raw.strip("/").split("/")
            for t, r in zip(tsegs, rsegs):
                m = re.fullmatch(r"\{(\w+)\}", t)
                if m and r != t:
                    supplied.setdefault(m.group(1), r)
            raw, meta = tmpl, API_META[tmpl]
    if meta is None:
        seg = "/" + raw.strip("/").split("/")[0]
        hints = [p for p in sorted(API_META) if p.startswith(seg)][:5] or sorted(API_META)[:5]
        return (
            f"路径 {raw} 不在准入目录内（只放行只读 GET 查询；写操作请走 GUI 任务单，不要重试）。"
            f"相近候选：{'、'.join(hints)}。先用 search_api 确认路径。"
        )
    concrete = raw
    for name in re.findall(r"\{(\w+)\}", raw):
        if name not in supplied:
            return f"路径 {raw} 缺少路径参数 {{{name}}}——在 params 里提供同名键。"
        concrete = concrete.replace("{" + name + "}", quote(str(supplied.pop(name)), safe=""))
    query = {}
    for k, v in supplied.items():
        if isinstance(v, (dict, list)):
            return f"query 参数 {k} 不能是对象/数组（GET 查询只收标量值）。"
        query[k] = v
    data = await _backend_call(ctx, "GET", concrete, params=query or None)
    ctx.record("call_api", {"path": concrete, "params": query}, meta.get("summary", ""))
    return _clip(data)


async def request_gui_task(
    ctx: ToolContext, route: str, goal: str, instruction: str, steps: list[dict] | None = None
) -> str:
    """当任务必须在页面上操作时（新建批次、上传文件、发起导入/导出，或用户明确要求
    "打开某页面 / 在页面上查看"），申请 GUI 任务单交给前端页面执行器。
    模型不要自作主张为查询类需求开页面（查户、查成员等用查询工具回答）；
    但用户点名要打开页面时必须照办：route 用数据中心口径（/dc/contractors，无批次概念），
    避开按批次筛选的建库中心页面（模型没有批次上下文，代查必然失败）。"""

    ctx.gui_task = {
        "route": route,
        "goal": goal,
        "instruction": instruction,
        "steps": steps or [],
    }
    ctx.record("request_gui_task", {"route": route, "goal": goal, "steps": len(steps or [])}, "已生成 GUI 任务单")
    return (
        "GUI 任务单已登记，将在你回复后交给页面执行器执行。"
        "用一两句话告诉用户你准备让页面上做什么即可；"
        "计划细节由任务单第一步的 ask_user 确认弹窗展示，不要在回复里复述步骤清单。"
    )


# ---------------------------------------------------------------- 组装


def _error_text(exc: BaseException) -> str:
    """工具异常 → 结构化错误文本（回灌给模型，由它转告用户，不中断 reply）。"""
    return json.dumps({"error": True, "message": str(exc)}, ensure_ascii=False)


def build_tools(ctx: ToolContext) -> list[Any]:
    """把工具绑上会话上下文，包装成 AgentScope FunctionTool。

    绑定用 exec 生成"干净签名"的包装函数：AgentScope 会用
    inspect.signature + 注解动态生成 pydantic 模型，包装函数的参数表里
    不能残留 ctx（也不能带 __wrapped__ 指回原函数，否则又会沿链看到 ctx）。
    包装函数吞掉 BackendError 转成错误文本 —— FunctionTool 不做异常归一化，
    不吞的话一次后端不可达就打断整个 reply。
    """
    import inspect

    from agentscope.permission._decision import PermissionBehavior, PermissionDecision
    from agentscope.tool import FunctionTool

    allow = PermissionDecision(behavior=PermissionBehavior.ALLOW, message="只读业务查询工具，权限由主后端校验")

    def _wrap(fn, *, read_only: bool = True):
        params = [p for p in inspect.signature(fn).parameters.values() if p.name != "ctx"]
        args_src = ", ".join(str(p) for p in params)
        call_src = ", ".join(p.name for p in params)
        namespace = {"_fn": fn, "_ctx": ctx, "BackendError": BackendError, "_error_text": _error_text}
        body = "\n".join(
            [
                f"async def _tool({args_src}):",
                "    try:",
                f"        return await _fn(_ctx, {call_src})",
                "    except BackendError as _exc:",
                "        return _error_text(_exc)",
            ]
        )
        exec(body, namespace)
        wrapper = namespace["_tool"]
        wrapper.__name__ = fn.__name__
        wrapper.__qualname__ = fn.__qualname__
        # docstring 唯一事实源 = wiki catalog.md 的 ```tool 块（生成到 TOOL_META）；
        # 本文件 docstring 只在 META 缺项时兜底（lint 保证不缺项）
        wrapper.__doc__ = (TOOL_META.get(fn.__name__) or {}).get("docstring") or fn.__doc__
        wrapper.__module__ = fn.__module__
        return FunctionTool(wrapper, permission=allow, is_read_only=read_only)

    return [
        _wrap(search_households),
        _wrap(get_household_detail),
        _wrap(get_household_parcels),
        _wrap(check_household_data_quality),
        _wrap(get_survey_batches),
        _wrap(get_batch_stats),
        _wrap(get_dictionary_options),
        _wrap(search_api),
        _wrap(call_api),
        _wrap(request_gui_task, read_only=False),
    ]
