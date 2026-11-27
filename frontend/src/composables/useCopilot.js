import { ref } from "vue";

import {
  fetchCopilotConfig,
  sendCopilotChat,
  streamCopilotChat,
} from "../api/copilot";
import { COPILOT_SYSTEM_PROMPT, getPageInstructions, PAGE_HINTS } from "../copilot/pageInstructions";
import { executeGuiSteps } from "../copilot/guiExecutor";
import { resolveApiBase } from "../api/serverConfig";
import router from "../router";

/**
 * AI 助手（页内 PageAgent）的会话状态与生命周期管理。
 *
 * 架构（2026-11-17 阶段 1 原型）：
 * - 本模块是**单例**：状态定义在模块顶层，页面任何角落共享同一份。
 * - PageAgent 懒加载：首次真正下发任务才 dynamic import('page-agent')，
 *   保证它的代码不进主包（页面加载速度零影响）。
 * - LLM 请求链路：PageAgent → customFetch(注入用户 JWT) →
 *   POST /api/v1/llm/chat/completions → 后端代理 → DashScope / vLLM。
 *   真实 LLM key 只在后端 .env，浏览器里只有用户自己的 JWT。
 * - 官方自带浮窗 Panel 在构造后立即 dispose，改用 CopilotPanel.vue 驱动；
 *   onAskUser 在构造完成**之后**再赋值一次，防止官方 Panel 内部
 *   覆盖我们的实现（官方文档：Panel 会接管 ask_user 的 UI）。
 *
 * 后续接 AgentScope 2.0 时：send() 里改为请求编排层服务，编排层再回派
 * GUI 任务单到本前端——本模块的对外接口（send/stop/answerAsk）保持不变。
 */

const TOKEN_KEY = "rural_land_token";

// ---- 单例状态（模块顶层） ----
const open = ref(false); // 抽屉开合
const messages = ref([]); // [{ id, role: 'user'|'assistant'|'question'|'status', content }]
const busy = ref(false); // 正在执行任务
const liveStatus = ref(""); // 实时动作（activity 事件流）
const llmReady = ref(false);
const model = ref("");
const displayName = ref(""); // 面板头部展示名（空 = 回退显示模型名）
const pendingQuestion = ref(null); // { id, question, resolve, reject }
const autoConfirmAll = ref(false); // "全部确认"模式：本会话后续确认卡不再弹，直接按"确认"通过
const elapsed = ref(0); // 当前任务已等待秒数（大模型推理慢时给用户"还活着"的感知）
const attachedFiles = ref(new Map()); // name → File（聊天框附件，GUI upload 步骤的注入源）
const liveTrace = ref([]); // 流式执行期间实时累积的工具调用（结束并入 assistant 消息的 trace）
const sessions = ref([]); // 历史会话列表 [{id, title, updatedAt, messages}]（localStorage 按用户隔离）
const currentSessionId = ref(null); // 当前会话 id（null = 尚未落第一条消息）

let executorAborted = false; // 结构化执行器的终止旗标（stopTask 置位）

let elapsedTimer = null;

function startElapsedTimer() {
  elapsed.value = 0;
  stopElapsedTimer();
  elapsedTimer = setInterval(() => {
    elapsed.value += 1;
  }, 1000);
}

function stopElapsedTimer() {
  if (elapsedTimer) {
    clearInterval(elapsedTimer);
    elapsedTimer = null;
  }
}

let agent = null;
let agentPromise = null;
let seq = 0;

function nextId() {
  seq += 1;
  return seq;
}

function push(role, content) {
  const message = { id: nextId(), role, content };
  messages.value.push(message);
  return message;
}

/** 弹出 agent 的提问，等用户在聊天面板里作答；signal 中止时拒绝。
 *  ⛔ item.id 必须复用 push 出的消息 id：面板用 isCurrentQuestion(消息id === pendingQuestion.id)
 *  决定渲染确认/取消按钮还是"已回答"，两个 id 各自生成的话永远不相等，卡片永远不可答。 */
function handleAskUser(question, signal) {
  // "全部确认"模式：结构化任务单的确认卡（signal 为空）一律自动通过；
  // PageAgent 的提问只对"计划确认类"自动通过（问题里带"确认…执行/是否确认"），
  // 取值类提问（如"批次名称用什么"）照常弹出等用户作答。
  if (autoConfirmAll.value && (!signal || /确认.{0,6}执行|是否确认|请确认|确认.{0,6}创建/.test(String(question || "")))) {
    push("status", `已自动确认（全部确认模式）：${String(question).slice(0, 80)}`);
    return Promise.resolve("确认");
  }
  return new Promise((resolve, reject) => {
    const message = push("question", question);
    const item = { id: message.id, question, resolve, reject };
    pendingQuestion.value = item;

    if (signal) {
      signal.addEventListener(
        "abort",
        () => {
          if (pendingQuestion.value === item) {
            pendingQuestion.value = null;
          }
          reject(new DOMException("aborted", "AbortError"));
        },
        { once: true },
      );
    }
  });
}

/** 用户回答 agent 提问（由 CopilotPanel 调用）。 */
export function answerAsk(text) {
  const item = pendingQuestion.value;
  if (!item) return;
  pendingQuestion.value = null;
  push("user", text);
  item.resolve(text);
}

/** 用户点「取消」拒绝当前提问：以 AbortError 拒绝。
 *  - 结构化执行器：runGuiTask 据此置 executorAborted，整单终止（提示"页面操作已被终止"）；
 *  - PageAgent 直连：与其自带 signal 中止同语义，agent 收到 AbortError 后停止。 */
export function cancelAsk() {
  const item = pendingQuestion.value;
  if (!item) return;
  pendingQuestion.value = null;
  autoConfirmAll.value = false; // 显式取消 = 关闭全部确认模式，避免"取消了还自动确认"的矛盾
  push("status", "已取消。");
  item.reject?.(new DOMException("用户取消", "AbortError"));
}

/** 开启"全部确认"：本会话后续任务单的确认卡不再弹，直接按"确认"通过。 */
export function enableAutoConfirmAll() {
  autoConfirmAll.value = true;
}

// ---- 会话附件（阶段 3：GUI upload 步骤的注入源） ----

/** 追加附件（CopilotPanel 的文件选择回调）。 */
export function addFiles(fileList) {
  for (const file of Array.from(fileList || [])) {
    attachedFiles.value.set(file.name, file);
  }
  // Map 原地变更不触发响应式，浅拷贝一份让 UI 刷新
  attachedFiles.value = new Map(attachedFiles.value);
}

export function removeFile(name) {
  attachedFiles.value.delete(name);
  attachedFiles.value = new Map(attachedFiles.value);
}

function clearFiles() {
  attachedFiles.value = new Map();
}

// ---- 会话历史（localStorage 按用户隔离；换后端持久化时只需替换这一段） ----

const SESSION_PREFIX = "rural_land_copilot_sessions_";
const MAX_SESSIONS = 50;

/** 从 JWT 里解出用户 id 做 key（AI 历史是个人数据，不同账号互不可见）。 */
function sessionStorageKey() {
  try {
    const token = localStorage.getItem(TOKEN_KEY) || "";
    const payload = JSON.parse(atob((token.split(".")[1] || "").replace(/-/g, "+").replace(/_/g, "/")));
    return SESSION_PREFIX + (payload?.sub || "anon");
  } catch {
    return SESSION_PREFIX + "anon";
  }
}

function loadSessions() {
  try {
    sessions.value = JSON.parse(localStorage.getItem(sessionStorageKey()) || "[]");
  } catch {
    sessions.value = [];
  }
}

function persistSessions() {
  try {
    localStorage.setItem(sessionStorageKey(), JSON.stringify(sessions.value.slice(0, MAX_SESSIONS)));
  } catch {
    /* 存储满等异常静默——历史丢得起，聊天不能丢 */
  }
}

function sessionTitle() {
  const first = messages.value.find((m) => m.role === "user");
  return String(first?.content || "新对话").slice(0, 30);
}

/** 把当前内存消息快照进会话列表（每轮对话结束/切换会话时调用）。 */
function persistCurrentSession() {
  if (!currentSessionId.value || !messages.value.length) return;
  const snapshot = messages.value
    .filter((m) => ["user", "assistant", "question", "status"].includes(m.role))
    .map((m) => ({
      id: m.id,
      role: m.role,
      content: String(m.content || "").slice(0, 2000),
      trace: Array.isArray(m.trace) ? m.trace.slice(0, 50) : [],
      elapsed: m.elapsed,
    }));
  const record = {
    id: currentSessionId.value,
    title: sessionTitle(),
    updatedAt: Date.now(),
    messages: snapshot,
  };
  const idx = sessions.value.findIndex((s) => s.id === record.id);
  if (idx >= 0) sessions.value[idx] = record;
  else sessions.value.unshift(record);
  sessions.value.sort((a, b) => b.updatedAt - a.updatedAt);
  persistSessions();
}

/** 开新对话（当前会话先落盘）。 */
export function newConversation() {
  persistCurrentSession();
  currentSessionId.value = `s_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
  messages.value = [];
  liveTrace.value = [];
  autoConfirmAll.value = false; // 全部确认模式跟随会话，开新对话复位
}

/** 恢复历史会话。 */
export function loadConversation(id) {
  if (currentSessionId.value) persistCurrentSession();
  const found = sessions.value.find((s) => s.id === id);
  if (!found) return;
  currentSessionId.value = id;
  liveTrace.value = [];
  messages.value = found.messages.map((m) => ({ ...m }));
}

/** 删除一条历史会话（删的是当前会话时顺带清屏）。 */
export function deleteConversation(id) {
  sessions.value = sessions.value.filter((s) => s.id !== id);
  persistSessions();
  if (currentSessionId.value === id) {
    currentSessionId.value = null;
    messages.value = [];
    liveTrace.value = [];
  }
}

loadSessions();

/** 放弃回答当前提问（等同停止任务）。 */
export function dismissAsk() {
  const item = pendingQuestion.value;
  if (!item) return;
  pendingQuestion.value = null;
  item.reject(new DOMException("dismissed", "AbortError"));
}

function bindAgentEvents(instance) {
  instance.addEventListener("activity", (event) => {
    const activity = event.detail || event.activity || null;
    if (!activity) return;

    if (activity.type === "thinking") {
      liveStatus.value = "正在思考…";
    } else if (activity.type === "executing") {
      liveStatus.value = `正在执行 ${activity.tool} …`;
    } else if (activity.type === "retrying") {
      liveStatus.value = `重试中（${activity.attempt}/${activity.maxAttempts}）`;
    } else if (activity.type === "error") {
      liveStatus.value = "";
      push("status", `执行异常：${activity.message}`);
    }
  });

  instance.addEventListener("statuschange", () => {
    if (instance.status === "stopped") {
      push("status", "任务已终止");
    }
  });
}

/** 懒创建 PageAgent 实例（幂等；失败会清掉缓存的 promise 允许重试）。 */
async function ensureAgent() {
  if (agent) return agent;
  if (agentPromise) return agentPromise;

  agentPromise = (async () => {
    const config = await fetchCopilotConfig();
    if (!config.enabled) {
      throw new Error("AI 助手未配置：管理员可在助手面板右上角「设置」里填写 LLM 服务并保存（立即生效）");
    }
    model.value = config.model || "";
    displayName.value = config.display_name || "";

    const [{ PageAgent }] = await Promise.all([import("page-agent")]);
    const token = localStorage.getItem(TOKEN_KEY) || "";

    const instance = new PageAgent({
      // baseURL 指向后端代理；PageAgent 自动拼 /chat/completions
      baseURL: `${resolveApiBase()}/llm`,
      model: config.model,
      apiKey: token || "unused", // 代理校验的是 Authorization 头（customFetch 注入），此值不外发
      language: "zh-CN",
      stepDelay: 0.3,
      maxSteps: 40,
      customFetch: (url, init = {}) => {
        const headers = new Headers(init.headers || {});
        if (token) {
          headers.set("Authorization", `Bearer ${token}`);
        }
        // 硬超时兜底（150s > 后端代理的 120s 超时）：防止上游挂死时前端永远等。
        // 保留 PageAgent 自己的 abort signal（任务终止用），两个信号取任一触发。
        const timeoutSignal = typeof AbortSignal.timeout === "function" ? AbortSignal.timeout(150000) : undefined;
        const signal =
          init.signal && timeoutSignal && typeof AbortSignal.any === "function"
            ? AbortSignal.any([init.signal, timeoutSignal])
            : (init.signal || timeoutSignal);
        return fetch(url, { ...init, headers, signal });
      },
      instructions: {
        system: COPILOT_SYSTEM_PROMPT,
        // wiki 注入口：后续把 ROUTE_HINTS 换成知识库检索结果
        getPageInstructions: (url) => getPageInstructions(url),
      },
    });

    // 关掉官方浮窗（Panel 会插自己的 DOM），由 CopilotPanel 驱动
    instance.panel?.dispose?.();
    // 防御：官方 Panel 构造时可能接管 onAskUser，这里再覆盖回我们的实现
    instance.onAskUser = (question, options) => handleAskUser(question, options?.signal);
    bindAgentEvents(instance);

    agent = instance;
    return instance;
  })();

  agentPromise.catch(() => {
    // 失败允许下次重试（如后端配置补上后无需刷新页面）
    agentPromise = null;
  });

  return agentPromise;
}

/** 打开面板：顺带探测服务端配置，未配置时给提示而不是让用户白等。 */
export async function openCopilot() {
  open.value = true;
  if (!llmReady.value && !agent) {
    const config = await fetchCopilotConfig();
    llmReady.value = config.enabled;
    model.value = config.model || "";
    displayName.value = config.display_name || "";
  }
}

/** 下发任务（聊天主入口）。
 *
 * 阶段 2 路由策略：消息先交服务端编排层（AgentScope）决策——
 * - 查询类：编排层直接调业务查询工具，返回结论文本；
 * - 页面操作类：编排层回 GUI 任务单，前端导航到目标页面后转交 PageAgent 执行；
 * - 编排服务不可达：回退阶段 1 的 PageAgent 直连模式（行为不变）。
 */
export async function send(text) {
  const trimmed = String(text ?? "").trim();
  if (!trimmed || busy.value) return;

  if (!currentSessionId.value) {
    currentSessionId.value = `s_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`;
  }
  push("user", trimmed);
  busy.value = true;
  liveStatus.value = "";
  liveTrace.value = [];
  startElapsedTimer();

  try {
    const history = messages.value
      .filter((m) => m.role === "user" || m.role === "assistant")
      .slice(-8)
      .map((m) => ({ role: m.role, content: String(m.content || "").slice(0, 500) }));

    const payload = {
      message: trimmed,
      history,
      files: [...attachedFiles.value.values()].map((f) => ({ name: f.name, size: f.size })),
      page_hints: PAGE_HINTS,
    };

    let result;
    try {
      // 流式优先：工具调用过程经 onTrace 实时进 liveTrace（面板"思考过程"块渲染）
      result = await streamCopilotChat(payload, {
        onTrace: (items) => {
          liveTrace.value = [...liveTrace.value, ...items];
        },
      });
    } catch (error) {
      // 409 = LLM 未配置（直连模式也一样跑不了），不回退，直接提示
      if (error?.status === 409 || error?.response?.status === 409) {
        push("assistant", "AI 助手未配置：管理员可在助手面板右上角「设置」里填写 LLM 服务并保存（立即生效）。");
        return;
      }
      liveStatus.value = "流式链路不可用，尝试整体返回模式…";
      try {
        result = await sendCopilotChat(payload);
      } catch (fallbackError) {
        if (fallbackError?.response?.status === 409) {
          push("assistant", "AI 助手未配置：管理员可在助手面板右上角「设置」里填写 LLM 服务并保存（立即生效）。");
          return;
        }
        liveStatus.value = "编排服务不可达，回退页内直连模式…";
        result = null;
      }
    }

    if (result) {
      if (result.gui_task) {
        push("assistant", result.answer || "准备在页面上执行该操作。");
        attachTrace(result);
        await runGuiTask(result.gui_task);
      } else {
        const message = push("assistant", result.answer || "（无回答）");
        attachTrace(result, message);
      }
      persistCurrentSession();
      clearFiles();
      return;
    }

    // ---- 回退：PageAgent 直连模式（阶段 1 行为） ----
    await executeOnAgent(trimmed);
    persistCurrentSession();
    clearFiles();
  } catch (error) {
    push("assistant", `执行出错：${error?.message || error}`);
    persistCurrentSession();
  } finally {
    busy.value = false;
    liveStatus.value = "";
    liveTrace.value = [];
    stopElapsedTimer();
  }
}

/** 把结果里的工具轨迹与耗时挂到刚推的 assistant 消息上（面板折叠块渲染源）。 */
function attachTrace(result, message) {
  const target = message || [...messages.value].reverse().find((m) => m.role === "assistant");
  if (!target) return;
  if (result.tool_trace?.length) target.trace = result.tool_trace;
  if (result.elapsed_seconds) target.elapsed = result.elapsed_seconds;
}

/** 结构化执行上下文：确认卡（3 分钟超时）+ 实时步骤状态。runGuiTask 与重规划重试共用。 */
function makeExecutorCtx() {
  return {
    ask: (question) =>
      new Promise((resolve, reject) => {
        const inner = handleAskUser(question, null);
        const timer = setTimeout(() => {
          executorAborted = true;
          reject(new DOMException("等待确认超时（3 分钟无应答）", "AbortError"));
        }, 180000);
        inner.then(
          (value) => {
            clearTimeout(timer);
            resolve(value);
          },
          (err) => {
            clearTimeout(timer);
            if (err?.name === "AbortError") executorAborted = true; // 用户取消/超时：终止而非重规划
            reject(err);
          },
        );
      }),
    onStep: (desc) => {
      liveStatus.value = desc;
    },
    files: attachedFiles.value,
  };
}

async function runStructuredSteps(steps) {
  executorAborted = false;
  liveTrace.value = []; // 清掉刚才思考过程的 trace：否则实时状态行（步骤 N/M）被隐藏
  const log = await executeGuiSteps(steps, makeExecutorCtx());
  return log;
}

/** 执行 GUI 任务单：优先结构化步骤（零 LLM）；失败回传编排层重规划一次；仍失败回退 PageAgent。 */
async function runGuiTask(guiTask) {
  const { route, instruction, steps } = guiTask || {};
  if (!instruction && !(steps || []).length) {
    push("status", "任务单缺少步骤与指令，已跳过。");
    return;
  }
  if (route && router.currentRoute.value.path !== route) {
    liveStatus.value = "正在打开目标页面…";
    await router.push(route).catch(() => {});
    await new Promise((resolve) => setTimeout(resolve, 800)); // 等页面挂载
  }

  let executedLog = [];
  if ((steps || []).length) {
    try {
      const log = await runStructuredSteps(steps);
      push("status", `页面操作完成（${log.length} 步，未调用模型）`);
      await reportGuiResult(guiTask, log, true);
      return;
    } catch (error) {
      if (executorAborted) {
        push("status", `页面操作已被终止（${error?.name === "AbortError" && error?.message ? error.message + "。" : "用户取消。"}`);
        return;
      }
      executedLog = error?.partialLog || [];
      open.value = true; // 失败时自动弹开面板：失败原因只显示在面板里，收着等于静默
      const failMsg = error?.message || String(error);
      push("status", `结构化执行失败（${failMsg}），已回传编排层重新规划…`);

      // 编排层有页面地图和原计划上下文，带着失败原因让它修正步骤重发一次，
      // 比回退页内 PageAgent（慢速 LLM 循环）快且稳。
      try {
        const replan = await sendCopilotChat({
          message:
            `[GUI 任务单执行失败反馈]\n目标：${guiTask.goal || guiTask.instruction || ""}\n` +
            `失败位置：第 ${executedLog.length + 1} 步\n错误：${failMsg}\n` +
            `已成功执行的步骤：\n${executedLog.map((s, i) => `${i + 1}. ${s}`).join("\n") || "（无，第一步就失败）"}\n` +
            `请结合页面地图修正 steps 并重新调用 request_gui_task 下发任务单（只下发剩余步骤，不要重复已完成动作）。`,
          history: messages.value
            .filter((m) => m.role === "user" || m.role === "assistant")
            .slice(-8)
            .map((m) => ({ role: m.role, content: String(m.content || "").slice(0, 500) })),
          files: [],
          page_hints: PAGE_HINTS,
        });
        if (replan?.gui_task && (replan.gui_task.steps || []).length) {
          push("status", `编排层已重新下发任务单（${replan.gui_task.steps.length} 步），继续执行…`);
          const log2 = await runStructuredSteps(replan.gui_task.steps);
          push("status", `重新规划后执行完成（${log2.length} 步，未调用页面模型）`);
          await reportGuiResult(replan.gui_task, log2, true);
          return;
        }
        push("status", "编排层未重新下发任务单，回退页内智能体…");
      } catch (replanError) {
        push("status", `重规划失败（${replanError?.message || replanError}），回退页内智能体…`);
      }
    }
  }
  // 兜底 PageAgent 前给指令注入上下文：用户已在任务开始前确认过计划，
  // 不要再为"是否按此执行"再问一次（这是用户反馈的二次打断）；仅破坏性操作需确认。
  const agentInstruction =
    `${instruction || ""}\n[执行上下文] 用户已确认过该任务计划并授权自动执行，` +
    `执行过程中不要再请求计划层面的确认；仅「删除/撤回/作废」等破坏性操作前需要用 ask_user 向用户确认。` +
    (autoConfirmAll.value ? `用户已开启"全部确认"模式，计划确认类提问会被自动通过。` : "");
  await executeOnAgent(agentInstruction);
}

/** GUI 任务单结果回传编排层：模型据此做收尾总结（闭环）。 */
async function reportGuiResult(guiTask, stepLog, ok) {
  try {
    const result = await sendCopilotChat({
      message: `[GUI 任务单执行反馈]\n目标：${guiTask.goal || guiTask.instruction || ""}\n方式：页面执行器（结构化步骤）\n结果：${ok ? "全部步骤执行成功" : "执行失败"}\n步骤记录：\n${stepLog.map((s, i) => `${i + 1}. ${s}`).join("\n")}`,
      history: messages.value.filter((m) => m.role === "user" || m.role === "assistant").slice(-8)
        .map((m) => ({ role: m.role, content: String(m.content || "").slice(0, 500) })),
      files: [],
      page_hints: PAGE_HINTS,
    });
    if (result?.answer) {
      push("assistant", result.answer);
    }
  } catch {
    push("assistant", "页面操作已完成（收尾总结生成失败，不影响结果）。");
  }
}

/** PageAgent 直连执行（回退模式与 GUI 任务单共用）。 */
async function executeOnAgent(instruction) {
  const instance = await ensureAgent();
  llmReady.value = true;
  const result = await instance.execute(instruction);
  const summary = result?.data?.trim();
  if (result?.success) {
    push("assistant", summary || "任务完成。");
  } else {
    push("assistant", summary || "任务未能完成，请检查页面状态后重试。");
  }
}

/** 终止当前任务（agent 复用，不销毁）。 */
export async function stopTask() {
  executorAborted = true;
  dismissAsk();
  if (agent && busy.value) {
    try {
      await agent.stop();
    } catch {
      // 终止失败不影响状态复位
    }
  }
}

/** 组合式入口：面板组件统一从这里取状态。 */
export function useCopilot() {
  return {
    open,
    messages,
    busy,
    liveStatus,
    liveTrace,
    llmReady,
    model,
    displayName,
    elapsed,
    pendingQuestion,
    autoConfirmAll,
    attachedFiles,
    sessions,
    currentSessionId,
    send,
    stopTask,
    answerAsk,
    newConversation,
    loadConversation,
    deleteConversation,
  };
}
