<template>
  <!-- 悬浮入口：固定右下角。仅 PC 端壳（AppLayout）挂载，移动端路由不渲染。 -->
  <button type="button" class="copilot-fab" aria-label="AI 助手" @click="openCopilot">
    <CopilotIcon :size="34" />
    <span class="copilot-fab-ring" aria-hidden="true"></span>
  </button>

  <el-drawer
    v-model="copilot.open.value"
    direction="rtl"
    size="440px"
    class="copilot-drawer"
    :append-to-body="true"
    :close-on-click-modal="false"
  >
    <template #header>
      <div class="copilot-header">
        <div class="copilot-header-main">
          <CopilotIcon :size="26" />
          <span class="copilot-title">AI 助手</span>
          <el-tag v-if="copilot.autoConfirmAll.value" size="small" type="warning" effect="plain" class="copilot-auto-tag">全部确认中</el-tag>
          <span v-if="displayLabel" class="copilot-model" :title="displayLabel">{{ displayLabel }}</span>
        </div>
        <div class="copilot-header-actions">
          <button
            type="button"
            class="copilot-gear"
            aria-label="新对话"
            title="新对话"
            @click="copilot.newConversation()"
          >
            <el-icon :size="16"><Plus /></el-icon>
          </button>
          <el-dropdown
            v-if="copilot.sessions.value.length"
            trigger="click"
            :append-to-body="true"
            @command="handleSessionCommand"
          >
            <button type="button" class="copilot-gear" aria-label="历史会话" title="历史会话">
              <el-icon :size="16"><Clock /></el-icon>
            </button>
            <template #dropdown>
              <el-dropdown-menu class="copilot-session-menu">
                <el-dropdown-item
                  v-for="s in copilot.sessions.value.slice(0, 20)"
                  :key="s.id"
                  :command="{ action: 'open', id: s.id }"
                >
                  <div class="copilot-session-item">
                    <span class="copilot-session-title">{{ s.title }}</span>
                    <span class="copilot-session-time">{{ formatTime(s.updatedAt) }}</span>
                    <el-icon
                      class="copilot-session-del"
                      :size="13"
                      title="删除该会话"
                      @click.stop="handleSessionCommand({ action: 'del', id: s.id })"
                    ><Delete /></el-icon>
                  </div>
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
          <button
            v-if="isAdmin"
            type="button"
            class="copilot-gear"
            aria-label="AI 助手设置"
            title="AI 助手设置"
            @click="openSettings"
          >
            <el-icon :size="16"><Setting /></el-icon>
          </button>
        </div>
      </div>
    </template>

    <div ref="listRef" class="copilot-messages" @scroll="autoScroll = isNearBottom()">
      <div v-if="!copilot.llmReady.value" class="copilot-tip copilot-tip-warn">
        <template v-if="isAdmin">
          AI 助手尚未配置：点击右上角
          <el-icon :size="12" style="vertical-align: -1px"><Setting /></el-icon>
          进入设置，填写 LLM 服务地址并测试通过即可启用（保存后立即生效，无需重启）。
        </template>
        <template v-else> AI 助手尚未启用，请联系管理员在系统设置中配置 LLM 服务。 </template>
      </div>
      <div v-else-if="copilot.messages.value.length === 0" class="copilot-tip">
        用一句话让我帮你操作当前页面，例如：<br />「帮我打开数据导入页，新建一个上传批次」
      </div>

      <template v-for="message in copilot.messages.value" :key="message.id">
        <div v-if="message.role === 'user'" class="copilot-row is-user">
          <div class="copilot-bubble is-user">{{ message.content }}</div>
        </div>

        <div v-else-if="message.role === 'assistant'" class="copilot-row is-assistant">
          <div class="copilot-bubble is-assistant">
            <div
              v-if="message.trace?.length"
              class="copilot-think"
              :class="{ 'is-open': openThinkIds.has(message.id) }"
              @click="toggleThink(message.id)"
            >
              <span class="copilot-think-head">
                <el-icon :size="12">
                  <ArrowDown v-if="openThinkIds.has(message.id)" />
                  <ArrowRight v-else />
                </el-icon>
                已深度思考（{{ message.trace.length }} 步工具调用<template v-if="message.elapsed"> · 用时 {{ message.elapsed }}s</template>）
              </span>
              <div v-if="openThinkIds.has(message.id)" class="copilot-think-body" @click.stop>
                <div v-for="(t, i) in message.trace" :key="i" class="copilot-think-line">
                  <span class="copilot-think-tool">{{ t.tool }}</span>
                  <span class="copilot-think-args">{{ thinkArgs(t) }}</span>
                  <span class="copilot-think-sum">{{ t.summary }}</span>
                </div>
              </div>
            </div>
            <div class="copilot-answer-text">{{ message.content }}</div>
          </div>
        </div>

        <div v-else-if="message.role === 'status'" class="copilot-row is-status">
          <div class="copilot-status-line">{{ message.content }}</div>
        </div>

        <div v-else-if="message.role === 'question'" class="copilot-row is-question">
          <div class="copilot-question-card">
            <div class="copilot-question-text">{{ message.content }}</div>
            <template v-if="isCurrentQuestion(message)">
              <div class="copilot-confirm-row">
                <el-button type="success" size="default" class="copilot-confirm-btn" @click="quickAnswer('确认')">确认</el-button>
                <el-button type="warning" plain size="default" class="copilot-confirm-btn" @click="confirmAll">全部确认</el-button>
                <el-button type="danger" plain size="default" class="copilot-confirm-btn" @click="cancelCurrentQuestion">取消</el-button>
              </div>
              <div class="copilot-answer-row">
                <el-input
                  v-model="answerText"
                  size="default"
                  placeholder="或输入其他回答，回车提交"
                  @keyup.enter="submitAnswer"
                />
                <el-button type="primary" size="default" @click="submitAnswer">回答</el-button>
              </div>
            </template>
            <div v-else class="copilot-answered">已回答</div>
          </div>
        </div>
      </template>

      <!-- 实时思考过程（流式 trace 事件，运行中展开、结束后并入消息折叠） -->
      <div v-if="copilot.busy.value && copilot.liveTrace.value.length" class="copilot-row is-assistant">
        <div class="copilot-bubble is-assistant">
          <div class="copilot-think is-open is-live">
            <span class="copilot-think-head">
              <span class="copilot-dot"></span>
              正在思考…（已调用 {{ copilot.liveTrace.value.length }} 步工具
              <template v-if="copilot.elapsed.value >= 3">· {{ copilot.elapsed.value }}s</template>）
            </span>
            <div class="copilot-think-body">
              <div v-for="(t, i) in copilot.liveTrace.value" :key="i" class="copilot-think-line">
                <span class="copilot-think-tool">{{ t.tool }}</span>
                <span class="copilot-think-args">{{ thinkArgs(t) }}</span>
                <span class="copilot-think-sum">{{ t.summary }}</span>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- 实时动作行（activity 事件流） -->
      <div v-if="copilot.busy.value && copilot.liveStatus.value && !copilot.liveTrace.value.length" class="copilot-row is-status">
        <div class="copilot-status-line is-live">
          <span class="copilot-dot"></span>
          {{ copilot.liveStatus.value }}
          <span v-if="copilot.elapsed.value >= 3" class="copilot-elapsed">· 已等待 {{ copilot.elapsed.value }}s</span>
        </div>
      </div>
    </div>

    <div class="copilot-input-area">
      <div class="copilot-input-box">
        <el-input
          v-model="draft"
          type="textarea"
          :autosize="{ minRows: 1, maxRows: 5 }"
          :disabled="copilot.busy.value"
          placeholder="有问题，尽管问"
          @keydown.enter.exact.prevent="handleSend"
        />
        <div class="copilot-input-toolbar">
          <div class="copilot-toolbar-left">
            <button
              type="button"
              class="copilot-attach"
              aria-label="添加附件"
              title="添加附件（配合「帮我上传数据」使用）"
              :disabled="copilot.busy.value"
              @click="fileInput?.click()"
            >
              <el-icon :size="16"><Paperclip /></el-icon>
            </button>
            <input
              ref="fileInput"
              type="file"
              multiple
              class="copilot-file-input"
              @change="handleFilePicked"
            />
            <span v-for="file in attachedList" :key="file.name" class="copilot-attachment">
              {{ file.name }}
              <button type="button" class="copilot-attachment-x" aria-label="移除附件" @click="removeFile(file.name)">
                ×
              </button>
            </span>
          </div>
          <div class="copilot-toolbar-right">
            <button v-if="copilot.busy.value" type="button" class="copilot-send is-stop" title="终止" @click="copilot.stopTask">
              <span class="copilot-stop-square"></span>
            </button>
            <button v-else type="button" class="copilot-send" :disabled="!canSend" title="发送" @click="handleSend">
              <el-icon :size="17"><Promotion /></el-icon>
            </button>
          </div>
        </div>
      </div>
      <div class="copilot-input-hint">内容由 AI 生成，仅供参考，请注意核实</div>
    </div>
  </el-drawer>

  <!-- 设置对话框（仅平台管理员）：LLM 服务配置 + 连通性测试 -->
  <el-dialog
    v-model="settingsOpen"
    title="AI 助手设置"
    width="560px"
    :append-to-body="true"
    :close-on-click-modal="false"
  >
    <el-alert
      v-if="settingsDetail.source === 'db' || settingsDetail.source === 'env'"
      type="info"
      :closable="false"
      class="copilot-settings-alert"
    >
      当前生效配置来源：{{ settingsDetail.source === "db" ? "系统设置（本页保存）" : "backend/.env（本页保存后将优先于 .env）" }}
      <template v-if="settingsDetail.api_key_masked">｜Key：{{ settingsDetail.api_key_masked }}</template>
    </el-alert>

    <el-form label-width="96px" label-position="left">
      <el-form-item label="服务商">
        <div class="copilot-presets">
          <button
            v-for="preset in PROVIDER_PRESETS"
            :key="preset.id"
            type="button"
            class="copilot-preset"
            :class="{ 'is-active': settingsForm.base_url === preset.url }"
            :title="preset.url"
            @click="applyPreset(preset)"
          >
            <span class="copilot-preset-logo" :style="{ background: preset.color }">{{ preset.logo }}</span>
            {{ preset.name }}
          </button>
        </div>
        <div class="copilot-form-hint">点击图标自动填入服务地址；再填 API Key、拉取模型列表即可</div>
      </el-form-item>
      <el-form-item label="服务地址">
        <el-input
          v-model="settingsForm.base_url"
          placeholder="https://dashscope.aliyuncs.com/compatible-mode/v1"
          clearable
        />
        <div class="copilot-form-hint">OpenAI 兼容接口地址；内网 vLLM / Ollama 填 http://主机:端口/v1</div>
      </el-form-item>
      <el-form-item label="API Key">
        <el-input
          v-model="settingsForm.api_key"
          type="password"
          show-password
          :placeholder="settingsDetail.api_key_masked ? `已保存（${settingsDetail.api_key_masked}），留空保持不变` : 'sk-...'"
        />
        <div class="copilot-form-hint">只在服务端保存，任何界面都不回显明文</div>
      </el-form-item>
      <el-form-item label="模型">
        <div class="copilot-model-row">
          <el-select
            v-model="settingsForm.model"
            class="copilot-model-select"
            filterable
            allow-create
            default-first-option
            :loading="loadingModels"
            placeholder="拉取列表后选择，或直接输入模型名"
            @visible-change="handleModelDropdownOpen"
          >
            <el-option v-for="item in modelOptions" :key="item" :label="item" :value="item" />
          </el-select>
          <el-button :loading="loadingModels" @click="loadModels(true)">拉取列表</el-button>
        </div>
        <div class="copilot-form-hint">
          {{ modelOptions.length ? `共 ${modelOptions.length} 个可用模型` : "可先填好地址与 Key 后拉取；个别服务不支持列清单时可直接手输" }}
        </div>
      </el-form-item>
      <el-form-item label="显示名称">
        <el-input
          v-model="settingsForm.display_name"
          placeholder="留空则显示模型名（模型名过长时建议起个别名）"
          clearable
          :maxlength="50"
        />
      </el-form-item>
    </el-form>

    <el-alert
      v-if="testResult"
      :type="testResult.ok ? 'success' : 'error'"
      :closable="false"
      class="copilot-settings-alert"
    >
      <template v-if="testResult.ok">
        连接成功（{{ testResult.latency_ms }}ms），模型回复：{{ testResult.reply || "（空）" }}
      </template>
      <template v-else> 测试失败：{{ testResult.error }} </template>
    </el-alert>

    <template #footer>
      <el-button :loading="testing" @click="handleTest">测试连接</el-button>
      <el-button type="primary" :loading="saving" @click="handleSave">保存</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, nextTick, onMounted, ref, watch } from "vue";
import {
  ArrowDown,
  ArrowRight,
  Clock,
  Delete,
  Paperclip,
  Plus,
  Promotion,
  Setting,
} from "@element-plus/icons-vue";
import { ElMessage } from "element-plus";

import { fetchCopilotConfig, saveCopilotConfig, testCopilotConfig, fetchCopilotModels } from "../api/copilot";
import { useCopilot, answerAsk, cancelAsk, openCopilot, addFiles, removeFile } from "../composables/useCopilot";
import { useAuthStore } from "../stores/auth";
import CopilotIcon from "./CopilotIcon.vue";

const copilot = useCopilot();
const authStore = useAuthStore();

const isAdmin = computed(() => authStore.user?.roleCode === "platform_admin");

const draft = ref("");
const answerText = ref("");
const listRef = ref(null);
const autoScroll = ref(true);
const fileInput = ref(null);

/** 有文字或有附件即可发送（纯附件+一句话是"帮我上传数据"的标准用法）。 */
const canSend = computed(() => Boolean(draft.value.trim()) || copilot.attachedFiles.value.size > 0);

const attachedList = computed(() => [...copilot.attachedFiles.value.values()]);

function handleFilePicked(event) {
  addFiles(event.target.files);
  event.target.value = ""; // 允许重复选同一个文件
}

/** 面板头部芯片文案：展示名优先，为空回退模型名。 */
const displayLabel = computed(() => {
  const name = String(copilot.displayName.value || "").trim();
  return name || String(copilot.model.value || "").trim();
});

// ---- 设置对话框状态 ----
const settingsOpen = ref(false);
const settingsForm = ref({ base_url: "", api_key: "", model: "", display_name: "" });
const settingsDetail = ref({});
const testing = ref(false);
const saving = ref(false);
const testResult = ref(null);
const modelOptions = ref([]);
const loadingModels = ref(false);

/**
 * 国内主流 LLM 服务商快捷预置（点击图标回填服务地址）。
 * ⛔ 地址均为官方 OpenAI 兼容端点，2026-11-17 逐一核实：
 * - MiniMax 大陆地址是 api.minimaxi.com（多一个 i，官方文档明确）；
 *   旧 api.minimax.chat/v1/text/chatcompletion_v2 路径已标记弃用，不采用。
 * - 智谱兼容 OpenAI 全部 endpoint，Chat Completions 标准地址为 /api/paas/v4。
 * - 豆包走火山方舟 Ark /api/v3（OpenAI 兼容）。
 * 模型名不预置（各平台迭代快），让用户通过 /models 拉取，保证不过期。
 */
const PROVIDER_PRESETS = [
  { id: "qwen", name: "通义千问", logo: "Q", color: "#615ced", url: "https://dashscope.aliyuncs.com/compatible-mode/v1" },
  { id: "deepseek", name: "DeepSeek", logo: "D", color: "#4d6bfe", url: "https://api.deepseek.com/v1" },
  { id: "kimi", name: "Kimi", logo: "K", color: "#1f2329", url: "https://api.moonshot.cn/v1" },
  { id: "glm", name: "智谱GLM", logo: "G", color: "#2e5ce6", url: "https://open.bigmodel.cn/api/paas/v4" },
  { id: "minimax", name: "MiniMax", logo: "M", color: "#e2373c", url: "https://api.minimaxi.com/v1" },
  { id: "doubao", name: "豆包方舟", logo: "豆", color: "#0b5cff", url: "https://ark.cn-beijing.volces.com/api/v3" },
  { id: "ollama", name: "Ollama本机", logo: "O", color: "#334155", url: "http://127.0.0.1:11434/v1" },
];

/** 点服务商图标：回填地址，清掉旧模型选择与测试结果（Key 让用户自己填）。 */
function applyPreset(preset) {
  settingsForm.value.base_url = preset.url;
  settingsForm.value.model = "";
  modelOptions.value = [];
  testResult.value = null;
}

/** 拉取模型清单。silent=true 时失败不弹错（自动触发场景），手动点击才报错。 */
async function loadModels(notifyOnError = false) {
  const base_url = settingsForm.value.base_url.trim();
  if (!base_url) {
    if (notifyOnError) ElMessage.warning("请先填写服务地址");
    return;
  }
  loadingModels.value = true;
  try {
    const ids = await fetchCopilotModels({
      base_url,
      api_key: settingsForm.value.api_key.trim(),
    });
    modelOptions.value = ids;
    if (!ids.length && notifyOnError) {
      ElMessage.warning("上游返回了空模型清单");
    }
  } catch (error) {
    modelOptions.value = [];
    if (notifyOnError) {
      const detail = error?.response?.data?.detail || error?.message || error;
      ElMessage.error(`拉取模型列表失败：${detail}`);
    }
  } finally {
    loadingModels.value = false;
  }
}

/** 下拉展开时才自动拉取（避免每次改地址都打上游）。 */
function handleModelDropdownOpen(visible) {
  if (visible && !modelOptions.value.length && !loadingModels.value) {
    loadModels(false);
  }
}

function isNearBottom() {
  const el = listRef.value;
  if (!el) return true;
  return el.scrollHeight - el.scrollTop - el.clientHeight < 40;
}

function scrollToBottom() {
  nextTick(() => {
    if (listRef.value && autoScroll.value) {
      listRef.value.scrollTop = listRef.value.scrollHeight;
    }
  });
}

watch(() => copilot.messages.value.length, scrollToBottom);
watch(() => copilot.liveStatus.value, scrollToBottom);
watch(() => copilot.liveTrace.value.length, scrollToBottom);

// ---- 确认卡置顶 + 自动弹开 ----
// EP 弹层 z-index 按打开顺序递增：抽屉先开（≈2000），GUI 执行器随后打开的页面弹窗
// （如"新建调查批次"）连同全屏遮罩会盖住抽屉，确认卡看得见点不着。
// ⛔ 另外 PageAgent 执行期间会铺一层全屏 SimulatorMask（@page-agent/page-controller，
// z-index 2147483641，吞掉全部鼠标/滚轮/键盘事件）——ask_user 等待回答时它仍在前台，
// 5000 级别的抽屉照样点不着（官方假设用它自带 Panel，在 mask 之上；我们的抽屉不是）。
// 有待回答提问时：① 抽屉 overlay 顶到 mask 之上（2147483642）；
// ② 广播 PageAgent::EnablePassThrough 让 mask 放行真实点击（双保险，无 mask 时是 no-op）；
// 回答后还原 EP 原值。抽屉若处于收起状态则自动弹开。
const PAGE_AGENT_MASK_Z = 2147483641;
let drawerZBackup = "";
watch(
  () => copilot.pendingQuestion.value,
  (item) => {
    if (item && !copilot.open.value) {
      copilot.open.value = true;
    }
    if (item) {
      // 先放行再等 overlay 挂载：mask 的监听方在 SimulatorMask 构造时注册，事件立即生效
      window.dispatchEvent(new Event("PageAgent::EnablePassThrough"));
    }
    // 抽屉若是刚被弹开，overlay 要等 EP 挂载完成才查得到，延后一拍再操作 z-index
    setTimeout(() => {
      const overlay = document.querySelector(".el-drawer.copilot-drawer")?.closest(".el-overlay");
      if (!overlay) return;
      if (item) {
        drawerZBackup = overlay.style.zIndex || drawerZBackup || "";
        overlay.style.zIndex = String(PAGE_AGENT_MASK_Z + 10);
      } else if (drawerZBackup !== "") {
        overlay.style.zIndex = drawerZBackup;
      }
    }, 350);
  },
);
watch(
  () => copilot.open.value,
  (value) => {
    if (value) scrollToBottom();
  },
);

onMounted(scrollToBottom);

function handleSend() {
  const text = draft.value.trim();
  if ((!text && !copilot.attachedFiles.value.size) || copilot.busy.value) return;
  draft.value = "";
  autoScroll.value = true;
  copilot.send(text || "请上传我附上的文件");
}

function isCurrentQuestion(message) {
  return copilot.pendingQuestion.value?.id === message.id;
}

// ---- 思考过程折叠（结束后默认收起，点头部展开） ----
const openThinkIds = ref(new Set());

function toggleThink(id) {
  const next = new Set(openThinkIds.value);
  if (next.has(id)) next.delete(id);
  else next.add(id);
  openThinkIds.value = next;
}

/** 工具调用行的参数摘要（只留关键键值，超长截断）。 */
function thinkArgs(t) {
  const args = t?.args || {};
  const parts = Object.entries(args)
    .slice(0, 3)
    .map(([k, v]) => `${k}=${String(v).slice(0, 30)}`);
  return parts.join(" ");
}

// ---- 历史会话下拉 ----
function handleSessionCommand({ action, id }) {
  if (action === "open") {
    autoScroll.value = true;
    copilot.loadConversation(id);
    scrollToBottom();
  } else if (action === "del") {
    copilot.deleteConversation(id);
  }
}

function formatTime(ts) {
  if (!ts) return "";
  const d = new Date(ts);
  const sameDay = new Date().toDateString() === d.toDateString();
  const hhmm = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  return sameDay ? hhmm : `${d.getMonth() + 1}-${d.getDate()} ${hhmm}`;
}

function submitAnswer() {
  const text = answerText.value.trim();
  if (!text) return;
  answerText.value = "";
  autoScroll.value = true;
  answerAsk(text);
}

/** 快捷确认：等价于输入"确认"提交。 */
function quickAnswer(text) {
  autoScroll.value = true;
  answerAsk(text);
}

/** 取消当前提问：终止任务单执行（或让页内 agent 停止）。 */
function cancelCurrentQuestion() {
  autoScroll.value = true;
  cancelAsk();
}

/** 全部确认：本次回答"确认"，且本会话后续确认卡不再弹，自动通过。 */
function confirmAll() {
  copilot.autoConfirmAll.value = true;
  autoScroll.value = true;
  answerAsk("确认");
}

// ---- 设置对话框逻辑 ----
async function openSettings() {
  const detail = await fetchCopilotConfig();
  settingsDetail.value = detail || {};
  settingsForm.value = {
    base_url: detail?.base_url || "",
    api_key: "", // key 不回显，留空 = 保持已保存值
    model: detail?.model || "",
    display_name: detail?.display_name || "",
  };
  modelOptions.value = [];
  testResult.value = null;
  settingsOpen.value = true;
}

async function handleTest() {
  testing.value = true;
  testResult.value = null;
  try {
    const result = await testCopilotConfig({
      base_url: settingsForm.value.base_url.trim(),
      api_key: settingsForm.value.api_key.trim(),
      model: settingsForm.value.model.trim(),
    });
    testResult.value = result || { ok: false, error: "空响应" };
  } catch (error) {
    const detail = error?.response?.data?.detail || error?.message || error;
    testResult.value = { ok: false, error: detail };
  } finally {
    testing.value = false;
  }
}

async function handleSave() {
  saving.value = true;
  try {
    const detail = await saveCopilotConfig({
      base_url: settingsForm.value.base_url.trim(),
      api_key: settingsForm.value.api_key.trim(),
      model: settingsForm.value.model.trim(),
      display_name: settingsForm.value.display_name.trim(),
    });
    // 保存后立即刷新助手可用状态（免重启）
    copilot.llmReady.value = Boolean(detail?.enabled);
    copilot.model.value = detail?.model || "";
    copilot.displayName.value = detail?.display_name || "";
    settingsDetail.value = detail || {};
    testResult.value = null;
    ElMessage.success("AI 助手配置已保存，立即生效");
    settingsOpen.value = false;
  } catch (error) {
    const detail = error?.response?.data?.detail || error?.message || error;
    ElMessage.error(`保存失败：${detail}`);
  } finally {
    saving.value = false;
  }
}
</script>

<style scoped>
/* 悬浮按钮：机甲风——深色金属底 + 机器人头像 + 呼吸光环 */
.copilot-fab {
  position: fixed;
  right: 24px;
  bottom: 28px;
  z-index: 1900; /* 低于 el-drawer 默认 z-index，避免盖住抽屉 */
  width: 56px;
  height: 56px;
  border: 1px solid rgba(124, 147, 171, 0.55);
  border-radius: 50%;
  background: radial-gradient(circle at 32% 28%, #3e5266 0%, #1b2836 55%, #0b131d 100%);
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  box-shadow: 0 4px 16px rgba(10, 20, 32, 0.45);
  transition: transform 0.15s ease, box-shadow 0.15s ease;
  padding: 0;
}
.copilot-fab:hover {
  transform: translateY(-2px);
  box-shadow: 0 6px 20px rgba(53, 240, 255, 0.28);
}
.copilot-fab-ring {
  position: absolute;
  inset: -3px;
  border-radius: 50%;
  border: 1.5px solid rgba(53, 240, 255, 0.55);
  animation: copilot-ring-pulse 2.4s ease-in-out infinite;
  pointer-events: none;
}
@keyframes copilot-ring-pulse {
  0%,
  100% {
    opacity: 0.15;
    transform: scale(1);
  }
  50% {
    opacity: 0.85;
    transform: scale(1.05);
  }
}

.copilot-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
}
.copilot-header-actions {
  display: flex;
  align-items: center;
  gap: 2px;
}
.copilot-header-main {
  display: flex;
  align-items: center;
  gap: 8px;
}
.copilot-title {
  font-size: 16px;
  font-weight: 600;
  color: #303133;
}
.copilot-model {
  font-size: 12px;
  color: #909399;
  background: #f4f4f5;
  border-radius: 10px;
  padding: 1px 8px;
  max-width: 200px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.copilot-gear {
  border: none;
  background: transparent;
  color: #909399;
  cursor: pointer;
  width: 28px;
  height: 28px;
  border-radius: 6px;
  display: flex;
  align-items: center;
  justify-content: center;
}
.copilot-gear:hover {
  color: #2f70a2;
  background: #ecf5ff;
}

.copilot-messages {
  flex: 1;
  overflow-y: auto;
  padding: 12px 16px;
  background: #f7f8fa;
}
.copilot-tip {
  margin-top: 32px;
  text-align: center;
  font-size: 13px;
  color: #909399;
  line-height: 1.8;
}
.copilot-tip-warn {
  color: #b88230;
  background: #fdf6ec;
  border: 1px solid #f3dcb3;
  border-radius: 8px;
  padding: 10px 12px;
  margin-top: 16px;
  text-align: left;
}

.copilot-row {
  display: flex;
  margin-bottom: 12px;
}
.copilot-row.is-user {
  justify-content: flex-end;
}
.copilot-row.is-assistant {
  justify-content: flex-start;
}
.copilot-row.is-status {
  justify-content: center;
}

.copilot-bubble {
  max-width: 82%;
  border-radius: 0;
  padding: 8px 12px;
  font-size: 14px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
}
.copilot-bubble.is-user {
  background: #2f70a2;
  color: #fff;
}
.copilot-bubble.is-assistant {
  background: #ffffff;
  color: #303133;
  border: 1px solid #e4e7ed;
}

.copilot-status-line {
  font-size: 12px;
  color: #909399;
}
.copilot-status-line.is-live {
  display: flex;
  align-items: center;
  gap: 6px;
}
.copilot-elapsed {
  color: #b0b3b8;
}
.copilot-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #35f0ff;
  box-shadow: 0 0 6px rgba(53, 240, 255, 0.8);
  animation: copilot-pulse 1s ease-in-out infinite;
}
@keyframes copilot-pulse {
  0%,
  100% {
    opacity: 0.3;
  }
  50% {
    opacity: 1;
  }
}

/* agent 提问卡片：人机确认环节 */
.copilot-row.is-question {
  justify-content: flex-start;
}
.copilot-question-card {
  max-width: 92%;
  background: #ecf5ff;
  border: 1px solid #c6e2ff;
  border-radius: 0;
  padding: 10px 12px;
}
.copilot-question-text {
  font-size: 14px;
  color: #303133;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
}
.copilot-answer-row {
  display: flex;
  gap: 8px;
  margin-top: 10px;
}
.copilot-confirm-row {
  display: flex;
  gap: 10px;
  margin-top: 10px;
}
.copilot-confirm-btn {
  flex: 1;
}
.copilot-auto-tag {
  margin-left: 6px;
  flex-shrink: 0;
}
.copilot-answered {
  margin-top: 8px;
  font-size: 12px;
  color: #909399;
}

.copilot-input-area {
  border-top: 1px solid #e4e7ed;
  /* 横向不加 padding：输入框与上方消息区（.copilot-messages）左右边缘完全对齐 */
  padding: 12px 0 8px;
  background: #ffffff;
}

/* DeepSeek 式输入容器：圆角外框，textarea 无边框，工具行沉底 */
.copilot-input-box {
  border: 1px solid #dcdfe6;
  border-radius: 14px;
  padding: 8px 12px 6px;
  background: #ffffff;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}
.copilot-input-box:focus-within {
  border-color: #2f70a2;
  box-shadow: 0 0 0 2px rgba(47, 112, 162, 0.12);
}
.copilot-input-box :deep(.el-textarea__inner) {
  border: none;
  box-shadow: none;
  padding: 2px 0;
  font-size: 14px;
  resize: none;
}
.copilot-input-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 4px;
}
.copilot-toolbar-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  min-width: 0;
}
.copilot-toolbar-right {
  flex-shrink: 0;
}
.copilot-attach {
  border: none;
  background: transparent;
  color: #909399;
  width: 30px;
  height: 30px;
  border-radius: 8px;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  flex-shrink: 0;
}
.copilot-attach:hover:not(:disabled) {
  color: #2f70a2;
  background: #ecf5ff;
}
.copilot-attach:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.copilot-file-input {
  display: none;
}
.copilot-attachment {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  max-width: 160px;
  font-size: 12px;
  color: #2f70a2;
  background: #ecf5ff;
  border: 1px solid #c6e2ff;
  border-radius: 12px;
  padding: 2px 4px 2px 8px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.copilot-attachment-x {
  border: none;
  background: transparent;
  color: #909399;
  cursor: pointer;
  font-size: 14px;
  line-height: 1;
  padding: 0 2px;
}
.copilot-attachment-x:hover {
  color: #f56c6c;
}

/* 圆形发送 / 终止按钮 */
.copilot-send {
  width: 34px;
  height: 34px;
  border-radius: 50%;
  border: none;
  background: linear-gradient(135deg, #3a86c8 0%, #2f70a2 100%);
  color: #fff;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: opacity 0.15s ease, transform 0.15s ease;
}
.copilot-send:hover:not(:disabled) {
  transform: translateY(-1px);
  opacity: 0.92;
}
.copilot-send:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.copilot-send.is-stop {
  background: #f2f3f5;
  border: 1px solid #dcdfe6;
}
.copilot-stop-square {
  width: 11px;
  height: 11px;
  border-radius: 2px;
  background: #606266;
}

.copilot-input-hint {
  text-align: center;
  font-size: 11px;
  color: #c0c4cc;
  margin-top: 6px;
}

/* 思考过程块：结束后折叠成一行，点击展开明细 */
.copilot-think {
  border: 1px solid #ebeef5;
  border-radius: 0;
  background: #f7f8fa;
  margin-bottom: 8px;
  overflow: hidden;
  cursor: pointer;
}
.copilot-think.is-live {
  cursor: default;
}
.copilot-think-head {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 6px 10px;
  font-size: 12px;
  color: #8a919c;
}
.copilot-think-body {
  padding: 2px 10px 8px;
  cursor: default;
}
.copilot-think-line {
  display: flex;
  align-items: baseline;
  gap: 6px;
  font-size: 12px;
  line-height: 1.9;
  border-top: 1px dashed #e4e7ed;
  padding-top: 3px;
}
.copilot-think-line:first-child {
  border-top: none;
}
.copilot-think-tool {
  color: #2f70a2;
  font-weight: 500;
  flex-shrink: 0;
}
.copilot-think-args {
  color: #a8abb2;
  max-width: 40%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex-shrink: 1;
}
.copilot-think-sum {
  color: #606266;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  min-width: 0;
}

/* 历史会话下拉 */
.copilot-session-item {
  display: flex;
  align-items: center;
  gap: 8px;
  max-width: 260px;
}
.copilot-session-title {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.copilot-session-time {
  font-size: 11px;
  color: #c0c4cc;
  flex-shrink: 0;
}
.copilot-session-del {
  color: #c0c4cc;
  flex-shrink: 0;
}
.copilot-session-del:hover {
  color: #f56c6c;
}

/* 服务商快捷图标行 */
.copilot-presets {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  width: 100%;
}
.copilot-preset {
  display: flex;
  align-items: center;
  gap: 5px;
  border: 1px solid #dcdfe6;
  background: #ffffff;
  border-radius: 16px;
  padding: 4px 10px 4px 5px;
  font-size: 12px;
  color: #303133;
  cursor: pointer;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}
.copilot-preset:hover {
  border-color: #2f70a2;
  box-shadow: 0 1px 4px rgba(47, 112, 162, 0.25);
}
.copilot-preset.is-active {
  border-color: #2f70a2;
  background: #ecf5ff;
}
.copilot-preset-logo {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  color: #fff;
  font-size: 11px;
  font-weight: 600;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

/* 设置对话框 */
.copilot-settings-alert {
  margin-bottom: 12px;
}
.copilot-model-row {
  display: flex;
  gap: 8px;
  width: 100%;
}
.copilot-model-select {
  flex: 1;
}
.copilot-form-hint {
  font-size: 12px;
  color: #909399;
  line-height: 1.6;
  margin-top: 4px;
  width: 100%;
}
</style>
