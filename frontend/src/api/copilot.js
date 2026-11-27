import http from "./http";
import { resolveApiBase } from "./serverConfig";

/**
 * AI 助手（页内 PageAgent）相关接口。
 *
 * LLM 请求本身不走 axios（PageAgent 内部用自己的 fetch，由 useCopilot
 * 注入 JWT 后直接请求 /api/v1/llm/chat/completions），这里只封装
 * 配置管理类接口。
 */

/** 探测 AI 助手配置。所有人回 { enabled, model }；平台管理员额外回 base_url / api_key_masked / source。 */
export async function fetchCopilotConfig() {
  try {
    const { data } = await http.get("/llm/config", { timeout: 15000 });
    return data?.data || { enabled: false, model: "" };
  } catch {
    // 接口 503（未配置）/网络异常：统一按「不可用」处理，面板里给提示
    return { enabled: false, model: "" };
  }
}

/** 保存 LLM 配置（平台管理员）。api_key 留空 = 保持已保存的 key。返回保存后的生效配置。 */
export async function saveCopilotConfig(payload) {
  const { data } = await http.put("/llm/config", payload);
  return data?.data;
}

/** 连通性测试（平台管理员）。试填参数优先，留空用已保存配置；保存前即可测。 */
export async function testCopilotConfig(payload) {
  const { data } = await http.post("/llm/test", payload, { timeout: 40000 });
  return data?.data;
}

/** 拉取上游可用模型清单（平台管理员）。试填参数优先；失败抛错由调用方提示。 */
export async function fetchCopilotModels(payload) {
  const { data } = await http.post("/llm/models", payload, { timeout: 30000 });
  return data?.data || [];
}

/**
 * 编排层聊天（阶段 2）：消息先经 AgentScope 编排服务决策——
 * 查询类直接回答案，页面操作类回 GUI 任务单（前端转交 PageAgent 执行）。
 * 编排服务不可达时抛错，由调用方回退到 PageAgent 直连模式。
 */
export async function sendCopilotChat(payload) {
  const { data } = await http.post("/copilot/chat", payload, { timeout: 320000 });
  return data?.data || {};
}

/**
 * 流式聊天（SSE）：工具调用过程实时回传（onTrace 增量回调），结束返回完整结果。
 * 事件形态见编排服务 /chat/stream：start / trace{items,elapsed} / done / error。
 * - 409 等业务错误发生在流开始前：抛 Error（带 status 属性），调用方按需降级；
 * - 流内 error 事件：抛 Error（编排失败信息）；
 * - 320s 硬超时（AbortSignal.timeout），与编排层 REPLY_TIMEOUT 双保险。
 */
export async function streamCopilotChat(payload, { onTrace, signal } = {}) {
  const token = localStorage.getItem("rural_land_token") || "";
  const timeoutSignal = typeof AbortSignal.timeout === "function" ? AbortSignal.timeout(320000) : undefined;
  const finalSignal =
    signal && timeoutSignal && typeof AbortSignal.any === "function"
      ? AbortSignal.any([signal, timeoutSignal])
      : (signal || timeoutSignal);

  const resp = await fetch(`${resolveApiBase()}/copilot/chat/stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(payload),
    signal: finalSignal,
  });

  if (!resp.ok || !resp.body) {
    let detail = `HTTP ${resp.status}`;
    try {
      const body = await resp.json();
      detail = body?.detail || detail;
    } catch {
      /* 非 JSON 错误体，保留状态码文案 */
    }
    const err = new Error(detail);
    err.status = resp.status;
    throw err;
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let result = null;
  let pending = [];

  const flush = () => {
    if (pending.length && onTrace) {
      onTrace(pending);
      pending = [];
    }
  };

  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let idx;
    while ((idx = buffer.indexOf("\n\n")) >= 0) {
      const raw = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      const line = raw.split("\n").find((l) => l.startsWith("data: "));
      if (!line) continue;
      let evt;
      try {
        evt = JSON.parse(line.slice(6));
      } catch {
        continue;
      }
      if (evt.type === "trace") {
        pending.push(...(evt.items || []));
        flush();
      } else if (evt.type === "done") {
        result = {
          answer: evt.answer || "",
          tool_trace: evt.tool_trace || [],
          gui_task: evt.gui_task,
          elapsed_seconds: evt.elapsed_seconds || 0,
        };
      } else if (evt.type === "error") {
        throw new Error(evt.message || "编排失败");
      }
    }
  }
  flush();
  if (!result) throw new Error("流式响应中断（未收到完成事件）");
  return result;
}
