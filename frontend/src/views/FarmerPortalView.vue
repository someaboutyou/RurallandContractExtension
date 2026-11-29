<template>
  <div class="fp-page">
    <!-- 顶部 -->
    <header class="fp-header">
      <div class="fp-header__title">农村土地承包信息查询</div>
      <div class="fp-header__sub">拍身份证 · 查本户 · 提纠错</div>
    </header>

    <!-- 第 -1 步：拍摄引导（首次访问展示，之后可跳过） -->
    <section v-if="step === 'guide'" class="fp-card">
      <p class="fp-tip fp-tip--center">拍摄前请先看这一步</p>
      <svg viewBox="0 0 300 190" class="fp-guide-svg" role="img" aria-label="身份证拍摄示意">
        <!-- 背景桌面 -->
        <rect width="300" height="190" rx="14" fill="#eef4ef" />
        <!-- 身份证卡片：横向、头像朝左 -->
        <g transform="rotate(-2 150 95)">
          <rect x="55" y="45" width="190" height="120" rx="10" fill="#ffffff" stroke="#0f6e56" stroke-width="3" />
          <!-- 国徽/标题 -->
          <text x="150" y="72" text-anchor="middle" font-size="13" fill="#c33b3b" font-weight="600">居民身份证</text>
          <!-- 头像框（左侧） -->
          <rect x="68" y="84" width="38" height="52" rx="4" fill="#dcebe2" />
          <circle cx="87" cy="102" r="10" fill="#9cc7b1" />
          <path d="M72 136 q15 -14 30 0" fill="#9cc7b1" />
          <!-- 信息行 -->
          <rect x="116" y="92" width="100" height="7" rx="3.5" fill="#e3e9e3" />
          <rect x="116" y="106" width="84" height="7" rx="3.5" fill="#e3e9e3" />
          <rect x="116" y="120" width="92" height="7" rx="3.5" fill="#e3e9e3" />
          <rect x="68" y="148" width="148" height="8" rx="4" fill="#e9e5dc" />
        </g>
        <!-- 高亮四角 -->
        <g stroke="#0f6e56" stroke-width="4" fill="none" stroke-linecap="round">
          <path d="M40 28 h-14 v14" />
          <path d="M260 28 h14 v14" />
          <path d="M40 162 h-14 v-14" />
          <path d="M260 162 h14 v-14" />
        </g>
      </svg>
      <ul class="fp-guide-list">
        <li><b>横放</b>身份证人像面，头像朝左</li>
        <li>光线充足，<b>避免反光和阴影</b>遮住字</li>
        <li>证件<b>四角完整</b>，尽量占满画面</li>
        <li>拍完系统自动识别，认不出可多拍几次</li>
      </ul>
      <label class="fp-agree">
        <input v-model="guideSkipNext" type="checkbox" />
        <span>下次不再提示</span>
      </label>
      <button class="fp-btn fp-btn--primary" @click="finishGuide">开始拍摄</button>
    </section>

    <!-- 第 0 步：隐私告知 + 拍摄 -->
    <section v-if="step === 'capture'" class="fp-card">
      <p class="fp-tip">
        请拍摄<b>身份证人像面</b>，系统自动识别后为您查询本户的承包地块、合同与成员信息。
      </p>
      <label class="fp-agree">
        <input v-model="agreed" type="checkbox" />
        <span>
          本人知晓：身份证照片仅用于查询本人承包信息，识别后<b>立即丢弃、不保存</b>；
          查询记录将留存用于安全审计。
        </span>
      </label>
      <div v-if="lookupError" class="fp-error">
        <div class="fp-error__title">未查询到信息</div>
        <div class="fp-error__body">{{ lookupError }}</div>
      </div>
      <button class="fp-btn fp-btn--primary" :disabled="!agreed" @click="pickImage">
        📷 拍摄身份证人像面
      </button>
      <button class="fp-btn fp-btn--link" @click="step = 'guide'">查看拍摄示意</button>
      <p class="fp-hint">拍不清楚时系统会告诉您原因（太暗 / 模糊 / 太远），按提示重拍即可</p>
      <input
        ref="fileInput"
        type="file"
        accept="image/jpeg,image/png"
        capture="environment"
        class="fp-hidden"
        @change="onFilePicked"
      />
    </section>

    <!-- 识别中 -->
    <section v-else-if="step === 'recognizing'" class="fp-card fp-center">
      <div class="fp-spinner"></div>
      <p>正在识别身份证…</p>
    </section>

    <!-- 确认页 -->
    <section v-else-if="step === 'confirm'" class="fp-card">
      <p class="fp-tip">识别到以下农户，请确认是否为您的信息：</p>
      <div class="fp-summary">
        <div class="fp-summary__row"><span>所在村组</span><b>{{ summary.groupName || '—' }}</b></div>
        <div class="fp-summary__row"><span>户主</span><b>{{ summary.headSurname }}</b></div>
        <div class="fp-summary__row"><span>家庭成员</span><b>{{ summary.memberCount }} 人</b></div>
      </div>
      <div class="fp-btn-row">
        <button class="fp-btn fp-btn--ghost" @click="resetToCapture">不是我，重新拍</button>
        <button class="fp-btn fp-btn--primary" @click="loadProfile">是我的，查看详情</button>
      </div>
    </section>

    <!-- 详情 + 纠错 -->
    <section v-else-if="step === 'detail' && profile" class="fp-detail">
      <div class="fp-card">
        <div class="fp-sec-title">基本信息</div>
        <div class="fp-row"><span>户主</span><b>{{ profile.headName }}</b></div>
        <div class="fp-row"><span>所在村组</span><b>{{ profile.groupName || '—' }}</b></div>
        <div class="fp-row"><span>家庭住址</span><b>{{ profile.address }}</b></div>
        <div class="fp-row"><span>调查状态</span><b>{{ profile.surveyStatus }}</b></div>
        <div class="fp-row"><span>查看身份</span><b>{{ viewerLabel }}</b></div>
        <div class="fp-field-actions">
          <button class="fp-mini" :class="{ 'fp-mini--active': hasPending(uidKey('survey_cbf_result', profile.contractorUid, '__head_wrong__')) }" @click="startHeadWrong">户主信息有误？</button>
        </div>
      </div>

      <div class="fp-card">
        <div class="fp-sec-head">
          <span class="fp-sec-title">家庭成员（{{ profile.familyMembers.length }}）</span>
          <button class="fp-mini" :class="{ 'fp-mini--active': hasPending(uidKey('survey_cbf_jtcy_result', profile.contractorUid, '__missing_member__')) }" @click="startMissingMember">＋ 缺少的成员</button>
        </div>
        <div v-for="m in profile.familyMembers" :key="m.memberUid" class="fp-member">
          <div class="fp-member__head">
            <b>{{ m.name }}</b>
            <span class="fp-tag" v-if="m.isHead">户主</span>
            <span class="fp-tag fp-tag--ghost" v-if="m.isCoOwner">共有人</span>
            <span class="fp-member__idno">{{ m.idNo }}</span>
          </div>
          <div class="fp-member__meta">与户主关系：{{ m.relationToHead || '—' }}</div>
          <div class="fp-field-actions">
            <button class="fp-mini" :class="{ 'fp-mini--active': hasPending(uidKey('survey_cbf_jtcy_result', m.memberUid, 'cyxm')) }" @click="startEdit('survey_cbf_jtcy_result', m.memberUid, 'cyxm', '成员姓名', m.name)">姓名有误</button>
            <button class="fp-mini" :class="{ 'fp-mini--active': hasPending(uidKey('survey_cbf_jtcy_result', m.memberUid, 'cyzjhm')) }" @click="startEdit('survey_cbf_jtcy_result', m.memberUid, 'cyzjhm', '成员证件号码', m.idNo)">证件号有误</button>
            <button class="fp-mini" :class="{ 'fp-mini--active': hasPending(uidKey('survey_cbf_jtcy_result', m.memberUid, 'yhzgx')) }" @click="startEdit('survey_cbf_jtcy_result', m.memberUid, 'yhzgx', '与户主关系', m.relationToHead)">关系有误</button>
          </div>
        </div>
      </div>

      <div class="fp-card">
        <div class="fp-sec-title">承包地块（{{ profile.parcels.length }}）</div>
        <p v-if="!profile.parcels.length" class="fp-hint">暂无地块信息</p>
        <div v-for="p in profile.parcels" :key="p.parcelUid" class="fp-parcel">
          <div class="fp-parcel__head">
            <b>{{ p.dkmc }}</b>
            <span class="fp-tag" v-if="p.isJbnt">基本农田</span>
            <button class="fp-mini fp-mini--map" @click="openMap(p)">🗺 看地图</button>
          </div>
          <div class="fp-kv"><span>地块编码</span><b>{{ p.dkbm }}</b></div>
          <div class="fp-kv"><span>合同面积(亩)</span><b>{{ p.contractAreaMu || '—' }}</b></div>
          <div class="fp-kv"><span>实测面积(亩)</span><b>{{ p.surveyAreaMu || '—' }}</b></div>
          <div class="fp-kv"><span>四至</span><b>东:{{ p.east || '—' }} 西:{{ p.west || '—' }} 南:{{ p.south || '—' }} 北:{{ p.north || '—' }}</b></div>
          <div class="fp-field-actions">
            <button class="fp-mini" :class="{ 'fp-mini--active': hasPending(uidKey('survey_dk_result', p.parcelUid, 'dkmc')) }" @click="startEdit('survey_dk_result', p.parcelUid, 'dkmc', '地块名称', p.dkmc)">名称有误</button>
            <button class="fp-mini" :class="{ 'fp-mini--active': hasPending(uidKey('survey_dk_result', p.parcelUid, 'scmj')) }" @click="startEdit('survey_dk_result', p.parcelUid, 'scmj', '实测面积（亩）', p.surveyAreaMu)">面积有误</button>
            <button class="fp-mini" :class="{ 'fp-mini--active': hasPending(uidKey('survey_dk_result', p.parcelUid, 'dkdz')) }" @click="startEdit('survey_dk_result', p.parcelUid, 'dkdz', '东至', p.east)">四至有误</button>
          </div>
        </div>
      </div>

      <div class="fp-card">
        <div class="fp-sec-title">承包合同</div>
        <p v-if="!profile.contracts.length" class="fp-hint">暂无合同信息</p>
        <div v-for="c in profile.contracts" :key="c.code" class="fp-kv-block">
          <div class="fp-kv"><span>合同编号</span><b>{{ c.code }}</b></div>
          <div class="fp-kv"><span>承包期限</span><b>{{ c.startDate || '—' }} 至 {{ c.endDate || '—' }}</b></div>
          <div class="fp-kv"><span>总面积(亩)</span><b>{{ c.totalAreaMu ?? '—' }}</b></div>
        </div>
      </div>

      <!-- 纠错编辑层：模态遮罩 + 固定底部抽屉，点遮罩空白处关闭 -->
      <div v-if="editing" class="fp-mask" @click.self="cancelEdit">
      <div class="fp-edit">
        <div class="fp-edit__bar">
          <div class="fp-edit__title">{{ editing.label }}</div>
          <button class="fp-edit__close" @click="cancelEdit">✕</button>
        </div>
        <!-- 已有待处理建议：只读查看农户自己提交过的内容，不再弹 toast 拦截 -->
        <template v-if="editing.viewOnly">
          <div class="fp-edit__old">当前值：{{ editing.current || '（空）' }}</div>
          <div v-for="r in editing.rows" :key="r.id" class="fp-pending">
            <div class="fp-pending__value">{{ correctionDetail(r) }}</div>
            <div v-if="r.reason" class="fp-pending__reason">理由：{{ r.reason }}</div>
            <div class="fp-correction__status fp-correction__status--pending">
              {{ statusLabel(r) }} · 调查员处理前暂不能重复提交；如需修改请联系村委会
            </div>
          </div>
          <div class="fp-btn-row">
            <button class="fp-btn fp-btn--ghost" @click="cancelEdit">关闭</button>
          </div>
        </template>
        <template v-else>
        <div v-if="editing.kind === 'field'" class="fp-edit__old">当前值：{{ editing.current || '（空）' }}</div>
        <div v-if="editing.kind === 'head'" class="fp-edit__old">当前登记户主：{{ editing.current }}</div>
        <div v-if="editing.kind === 'member'" class="fp-edit__old">本户现有 {{ profile.familyMembers.length }} 名成员，请填写缺少的成员信息</div>
        <template v-if="editing.kind === 'field'">
          <select v-if="editing.field === 'yhzgx'" v-model="editing.value" class="fp-input">
            <option value="" disabled>请选择正确的与户主关系</option>
            <option v-for="opt in profile.relationOptions || []" :key="opt.code" :value="opt.label">{{ opt.label }}</option>
          </select>
          <input v-else v-model="editing.value" class="fp-input" :placeholder="'请填写正确的' + editing.label" />
        </template>
        <template v-else>
          <input v-model="editing.name" class="fp-input" placeholder="姓名（必填）" />
          <input v-model="editing.idNo" class="fp-input" placeholder="身份证号码（必填）" />
          <select v-if="editing.kind === 'member'" v-model="editing.relation" class="fp-input">
            <option value="">与户主关系（可不选）</option>
            <option v-for="opt in profile.relationOptions || []" :key="opt.code" :value="opt.label">{{ opt.label }}</option>
          </select>
        </template>
        <textarea v-model="editing.reason" class="fp-textarea" placeholder="为什么觉得有错？（必填，例如：号码最后一位写错了）"></textarea>
        <label class="fp-evidence-label">佐证照片（可选，最多 5 张）</label>
        <input ref="evidenceInput" type="file" accept="image/jpeg,image/png" multiple class="fp-hidden" @change="onEvidencePicked" />
        <button class="fp-btn fp-btn--ghost" @click="pickEvidence">添加照片（{{ evidenceFiles.length }}）</button>
        <div class="fp-evidence-preview">
          <span v-for="(f, i) in evidenceFiles" :key="i" class="fp-evidence-chip">{{ f.name }}</span>
        </div>
        <div class="fp-btn-row">
          <button class="fp-btn fp-btn--ghost" @click="cancelEdit">取消</button>
          <button class="fp-btn fp-btn--primary" :disabled="submitting" @click="submitCorrection">提交纠错</button>
        </div>
        </template>
      </div>
      </div>

      <div class="fp-card">
        <div class="fp-sec-title">我的纠错记录</div>
        <p v-if="!myCorrections.length" class="fp-hint">还没有提交过纠错</p>
        <div
          v-for="c in myCorrections"
          :key="c.id"
          class="fp-correction"
          :class="{ 'fp-correction--link': c.fieldKey === '__parcel_location__' }"
          @click="c.fieldKey === '__parcel_location__' && openParcelMap(c)"
        >
          <div class="fp-correction__field">
            {{ correctionSummary(c) }}
            <span v-if="c.fieldKey === '__parcel_location__'" class="fp-correction__go">查看图形 ›</span>
          </div>
          <div class="fp-correction__body">
            {{ correctionDetail(c) }}
          </div>
          <div class="fp-correction__status" :class="'fp-correction__status--' + c.status">
            {{ statusLabel(c) }}
            <span v-if="c.status === 'rejected' && c.reviewNote">：{{ c.reviewNote }}</span>
          </div>
        </div>
      </div>

      <div class="fp-foot">
        <button class="fp-btn fp-btn--ghost" @click="resetToCapture">退出本户</button>
        <p class="fp-hint">如有异议也可联系村委会 · 页面关闭后需重新验证身份</p>
      </div>
    </section>

    <!-- 统一提示 -->
    <div v-if="toast" class="fp-toast">{{ toast }}</div>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref } from "vue";
import { useRouter } from "vue-router";
import { resolveApiBase } from "../api/serverConfig.js";

/**
 * 农户门户（/p，免登录）：
 * - ⛔ 不走 src/api/http.js——它的 401 拦截器会把匿名请求硬跳 PC 登录页；
 *   本页全部用原生 fetch + resolveApiBase()。
 * - 令牌放 sessionStorage：关页即失效，30 分钟只对"正在看的这次"生效。
 * - 拍照用 <input capture="environment"> 调系统相机：微信内置浏览器的
 *   getUserMedia 需要 HTTPS，而内网 http 部署只能走这条路。
 */

const TOKEN_KEY = "farmer_portal_token";
const TOKEN_TS_KEY = "farmer_portal_token_ts";
const GUIDE_SEEN_KEY = "farmer_portal_guide_seen";
const SESSION_MS = 30 * 60 * 1000;

// 首次访问先进引导页；看过（勾选过“不再提示”）直接进拍摄步
const step = ref(localStorage.getItem(GUIDE_SEEN_KEY) ? "capture" : "guide");
const guideSkipNext = ref(true);
const lookupError = ref("");
const agreed = ref(false);
const toast = ref("");
const summary = ref(null);
const profile = ref(null);
const myCorrections = ref([]);
const editing = ref(null);
const evidenceFiles = ref([]);
const submitting = ref(false);

const fileInput = ref(null);
const evidenceInput = ref(null);

const toastTimer = ref(null);
function showToast(msg, ms = 2600) {
  toast.value = msg;
  if (toastTimer.value) clearTimeout(toastTimer.value);
  toastTimer.value = setTimeout(() => (toast.value = ""), ms);
}

const viewerLabel = computed(() => {
  const v = profile.value?.viewer;
  if (!v) return "";
  if (v.role === "member") return `家庭成员（${v.name || "本人"}）`;
  return "户主本人";
});

function tokenValid() {
  const ts = Number(sessionStorage.getItem(TOKEN_TS_KEY) || 0);
  return Boolean(sessionStorage.getItem(TOKEN_KEY)) && Date.now() - ts < SESSION_MS;
}

function authHeaders() {
  return { "X-Farmer-Token": sessionStorage.getItem(TOKEN_KEY) || "" };
}

async function apiFetch(path, options = {}) {
  const resp = await fetch(resolveApiBase() + path, options);
  let body = null;
  try {
    body = await resp.json();
  } catch {
    body = null;
  }
  if (!resp.ok) {
    const message = body?.detail || body?.message || "操作失败，请稍后重试";
    throw new Error(message);
  }
  return body?.data ?? body;
}

// ---------------------------------------------------------------------------
// 拍摄 → 识别 → 确认
// ---------------------------------------------------------------------------

function pickImage() {
  fileInput.value?.click();
}

function finishGuide() {
  if (guideSkipNext.value) {
    localStorage.setItem(GUIDE_SEEN_KEY, "1");
  }
  step.value = "capture";
}

async function compressImage(file) {
  // 长边压到 1600px：OCR 引擎端侧同款基准，够识别且上传体积可控
  const bitmap = await createImageBitmap(file);
  const longSide = Math.max(bitmap.width, bitmap.height);
  const scale = Math.min(1, 1600 / longSide);
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(bitmap.width * scale);
  canvas.height = Math.round(bitmap.height * scale);
  canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close?.();
  return await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.92));
}

async function onFilePicked(event) {
  const file = event.target.files?.[0];
  event.target.value = "";
  if (!file) return;
  lookupError.value = "";
  step.value = "recognizing";
  try {
    const blob = await compressImage(file);
    const form = new FormData();
    form.append("image", new File([blob], "idcard.jpg", { type: "image/jpeg" }));
    const data = await apiFetch("/public/farmer/lookup", { method: "POST", body: form });
    sessionStorage.setItem(TOKEN_KEY, data.token);
    sessionStorage.setItem(TOKEN_TS_KEY, String(Date.now()));
    summary.value = data.summary;
    step.value = "confirm";
  } catch (err) {
    step.value = "capture";
    // 识别失败的原因直接显示在页面上（不是一闪而过的 tip）：
    // 查无/太暗/太远这类提示用户需要看清楚、对照修改重拍
    lookupError.value = err.message || "未识别到有效信息，请重拍身份证";
  }
}

function resetToCapture() {
  sessionStorage.removeItem(TOKEN_KEY);
  sessionStorage.removeItem(TOKEN_TS_KEY);
  summary.value = null;
  profile.value = null;
  myCorrections.value = [];
  editing.value = null;
  step.value = "capture";
}

// ---------------------------------------------------------------------------
// 详情
// ---------------------------------------------------------------------------

async function loadProfile() {
  step.value = "recognizing";
  try {
    const data = await apiFetch("/public/farmer/profile", { headers: authHeaders() });
    profile.value = data;
    await loadMyCorrections();
    step.value = "detail";
  } catch (err) {
    step.value = "capture";
    showToast(err.message);
  }
}

async function loadMyCorrections() {
  try {
    myCorrections.value = await apiFetch("/public/farmer/my-corrections", { headers: authHeaders() });
  } catch {
    myCorrections.value = [];
  }
}

function uidKey(table, uid, field) {
  return `${table}:${uid}:${field}`;
}

function hasPending(key) {
  return myCorrections.value.some(
    (c) => c.status === "pending" && uidKey(c.targetTable, c.targetUid, c.fieldKey) === key,
  );
}

function pendingRows(key) {
  return myCorrections.value.filter(
    (c) => c.status === "pending" && uidKey(c.targetTable, c.targetUid, c.fieldKey) === key,
  );
}

// 已有待处理建议：打开只读抽屉让农户回看自己提交了什么（而不是 toast 一闪而过）
function viewPending(key, label, current) {
  editing.value = {
    kind: "field",
    viewOnly: true,
    label: label + "（已提交建议，待处理）",
    current: current || "",
    rows: pendingRows(key),
  };
}

// ---------------------------------------------------------------------------
// 纠错（普通字段 + 特殊项：户主有误 / 缺少成员）
// ---------------------------------------------------------------------------

function startEdit(table, uid, field, label, currentValue) {
  const key = uidKey(table, uid, field);
  if (hasPending(key)) {
    viewPending(key, label, currentValue);
    return;
  }
  editing.value = { kind: "field", table, uid, field, label, value: "", reason: "", current: currentValue || "" };
  evidenceFiles.value = [];
}

function startHeadWrong() {
  const key = uidKey("survey_cbf_result", profile.value.contractorUid, "__head_wrong__");
  if (hasPending(key)) {
    viewPending(key, "户主信息（已提交建议，待处理）", startHeadWrongCurrent());
    return;
  }
  editing.value = {
    kind: "head",
    table: "survey_cbf_result",
    uid: profile.value.contractorUid,
    field: "__head_wrong__",
    label: "户主信息有误",
    current: [profile.value.headName, profile.value.familyMembers.find((m) => m.isHead)?.idNo].filter(Boolean).join(" · ") || "—",
    name: "",
    idNo: "",
    reason: "",
  };
  evidenceFiles.value = [];
}

function startHeadWrongCurrent() {
  return [profile.value.headName, profile.value.familyMembers.find((m) => m.isHead)?.idNo].filter(Boolean).join(" · ") || "—";
}

function startMissingMember() {
  const key = uidKey("survey_cbf_jtcy_result", profile.value.contractorUid, "__missing_member__");
  if (hasPending(key)) {
    viewPending(key, "补充家庭成员（已提交建议，待处理）", `现有 ${profile.value.familyMembers.length} 名成员`);
    return;
  }
  editing.value = {
    kind: "member",
    table: "survey_cbf_jtcy_result",
    uid: profile.value.contractorUid,
    field: "__missing_member__",
    label: "补充缺少的家庭成员",
    name: "",
    idNo: "",
    relation: "",
    reason: "",
  };
  evidenceFiles.value = [];
}

// 纠错记录里的特殊项展示成可读文本
function parseSpecial(c) {
  if (!c.fieldKey || !c.fieldKey.startsWith("__")) return null;
  try {
    return JSON.parse(c.newValue);
  } catch {
    return null;
  }
}

function correctionSummary(c) {
  if (c.fieldKey === "__parcel_location__") return "地块位置有误";
  const sp = parseSpecial(c);
  if (!sp) return c.fieldLabel;
  return sp.name + "（" + (sp.idNo || "").slice(0, 4) + "****" + (sp.idNo || "").slice(-4) + "）";
}

function correctionDetail(c) {
  const sp = parseSpecial(c);
  if (!sp) {
    let text = "建议值：" + c.newValue;
    if (c.appliedValue && c.appliedValue !== c.newValue) text += "（实际采用：" + c.appliedValue + "）";
    return text;
  }
  if (c.fieldKey === "__missing_member__") {
    return "建议新增成员：" + (sp.name || "") + (sp.relation ? "，与户主关系：" + sp.relation : "");
  }
  if (c.fieldKey === "__parcel_location__") {
    return "农户在地图上重绘了该地块的位置（点这条记录可在地图上查看）";
  }
  return "建议户主更正为：" + (sp.name || "") + "（证号 " + (sp.idNo || "") + "）";
}

function cancelEdit() {
  editing.value = null;
  evidenceFiles.value = [];
}

// 位置纠错记录可点击：跳到该地块的地图页回看所画边界
function openParcelMap(c) {
  if (c.targetUid) router.push("/p/map/" + c.targetUid);
}

function pickEvidence() {
  evidenceInput.value?.click();
}

async function onEvidencePicked(event) {
  const picked = Array.from(event.target.files || []);
  event.target.value = "";
  const merged = [...evidenceFiles.value, ...picked].slice(0, 5);
  if (picked.some((f) => f.size > 5 * 1024 * 1024)) {
    showToast("单张照片不能超过 5MB");
    return;
  }
  evidenceFiles.value = merged;
}

async function submitCorrection() {
  const e = editing.value;
  if (!e) return;
  if (!e.reason.trim()) {
    showToast("请填写纠错理由");
    return;
  }
  let entry;
  if (e.kind === "field") {
    if (!e.value.trim()) {
      showToast("请填写正确的值");
      return;
    }
    entry = {
      targetTable: e.table,
      targetUid: e.uid,
      fieldKey: e.field,
      newValue: e.value.trim(),
      reason: e.reason.trim(),
    };
  } else {
    const name = e.name.trim();
    const idNo = e.idNo.trim().toUpperCase();
    if (!name || !idNo) {
      showToast("姓名和身份证号码都是必填");
      return;
    }
    entry = {
      targetTable: e.table,
      targetUid: e.uid,
      fieldKey: e.field,
      newValue: JSON.stringify(
        e.kind === "member"
          ? { name, idNo, relation: e.relation.trim() }
          : { name, idNo },
      ),
      reason: e.reason.trim(),
    };
  }
  submitting.value = true;
  try {
    const form = new FormData();
    form.append("payload", JSON.stringify([entry]));
    for (const f of evidenceFiles.value) {
      form.append("files", f, f.name);
    }
    const rows = await apiFetch("/public/farmer/corrections", {
      method: "POST",
      headers: authHeaders(),
      body: form,
    });
    myCorrections.value = [...rows, ...myCorrections.value];
    editing.value = null;
    evidenceFiles.value = [];
    showToast("已提交，村委会核实后会处理");
  } catch (err) {
    showToast(err.message);
  } finally {
    submitting.value = false;
  }
}

// ---------------------------------------------------------------------------
// 地块地图
// ---------------------------------------------------------------------------

const router = useRouter();
function openMap(p) {
  router.push("/p/map/" + encodeURIComponent(p.parcelUid));
}

function statusLabel(c) {
  if (c.status === "accepted") return "已采纳";
  if (c.status === "rejected") return "未采纳";
  return "处理中";
}

onMounted(() => {
  // ⛔ 全局 styles.css 的 body { overflow: hidden } 会攵住 /p 页面滚动——
  // 挂上专用 class 打开滚动，卸载时移除（不影响 PC 端布局）
  document.body.classList.add("fp-body-scroll");
  if (!tokenValid()) {
    sessionStorage.removeItem(TOKEN_KEY);
    sessionStorage.removeItem(TOKEN_TS_KEY);
    return;
  }
  // 会话仍有效：直接回详情（刷新页面不丢）
  step.value = "recognizing";
  loadProfile();
});

onUnmounted(() => {
  document.body.classList.remove("fp-body-scroll");
});
</script>

<!-- 非 scoped：body class 的滚动开关 -->
<style>
body.fp-body-scroll {
  overflow: auto !important;
}
</style>

<style scoped>
.fp-page {
  max-width: 520px;
  margin: 0 auto;
  padding: 16px 14px 40px;
  font-family: system-ui, -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;
  color: #26302a;
  background: #f2f5f0;
  min-height: 100vh;
  box-sizing: border-box;
}
.fp-header {
  text-align: center;
  padding: 18px 0 6px;
}
.fp-header__title {
  font-size: 19px;
  font-weight: 600;
}
.fp-header__sub {
  font-size: 12px;
  color: #7a8a7e;
  margin-top: 4px;
}
.fp-card {
  background: #fff;
  border-radius: 14px;
  padding: 18px 16px;
  margin-top: 14px;
  box-shadow: 0 1px 4px rgba(31, 54, 38, 0.06);
}
.fp-center {
  text-align: center;
}
.fp-tip {
  font-size: 14px;
  line-height: 1.7;
  margin: 0 0 12px;
}
.fp-agree {
  display: flex;
  gap: 8px;
  font-size: 12px;
  color: #5d6b60;
  line-height: 1.6;
  background: #f4f7f2;
  border-radius: 10px;
  padding: 10px;
  margin-bottom: 14px;
}
.fp-agree input {
  margin-top: 3px;
}
.fp-btn {
  width: 100%;
  border: none;
  border-radius: 24px;
  padding: 13px 16px;
  font-size: 15px;
  cursor: pointer;
}
.fp-btn--primary {
  background: #0f6e56;
  color: #fff;
}
.fp-btn--primary:disabled {
  background: #b9c9c0;
}
.fp-btn--ghost {
  background: #fff;
  color: #0f6e56;
  border: 1px solid #9fd3c3;
}
.fp-btn-row {
  display: flex;
  gap: 10px;
  margin-top: 8px;
}
.fp-hint {
  font-size: 12px;
  color: #8b9a8f;
  text-align: center;
  margin: 10px 0 0;
}
.fp-hidden {
  display: none;
}
.fp-tip--center {
  text-align: center;
  font-weight: 600;
}
.fp-guide-svg {
  width: 100%;
  border-radius: 12px;
}
.fp-guide-list {
  margin: 12px 0;
  padding: 0 0 0 18px;
  font-size: 13px;
  line-height: 1.9;
  color: #3d4a41;
}
.fp-guide-list b {
  color: #0f6e56;
}
.fp-btn--link {
  width: 100%;
  background: none;
  border: none;
  color: #7a8a7e;
  font-size: 12px;
  margin-top: 10px;
  cursor: pointer;
  text-decoration: underline;
}
.fp-error {
  background: #fdf0f0;
  border: 1px solid #f0c8c8;
  border-radius: 10px;
  padding: 12px 14px;
  margin-bottom: 12px;
}
.fp-error__title {
  font-size: 13px;
  font-weight: 600;
  color: #a32d2d;
  margin-bottom: 4px;
}
.fp-error__body {
  font-size: 13px;
  line-height: 1.7;
  color: #7a4a4a;
  word-break: break-all;
}
.fp-spinner {
  width: 36px;
  height: 36px;
  border: 3px solid #d8e6de;
  border-top-color: #0f6e56;
  border-radius: 50%;
  animation: fp-spin 0.9s linear infinite;
  margin: 18px auto 10px;
}
@keyframes fp-spin {
  to {
    transform: rotate(360deg);
  }
}
.fp-summary {
  background: #f4f7f2;
  border-radius: 12px;
  padding: 6px 12px;
  margin-bottom: 14px;
}
.fp-summary__row {
  display: flex;
  justify-content: space-between;
  padding: 10px 0;
  font-size: 14px;
  border-bottom: 1px dashed #dde6de;
}
.fp-summary__row:last-child {
  border-bottom: none;
}
.fp-summary__row span {
  color: #7a8a7e;
}
.fp-sec-title {
  font-size: 15px;
  font-weight: 600;
  margin-bottom: 10px;
}
.fp-row,
.fp-kv {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  font-size: 13px;
  padding: 7px 0;
  border-bottom: 1px dashed #eef2ec;
}
.fp-row span,
.fp-kv span {
  color: #7a8a7e;
  flex-shrink: 0;
}
.fp-row b,
.fp-kv b {
  font-weight: 500;
  text-align: right;
  word-break: break-all;
}
.fp-kv-block {
  border-bottom: 1px dashed #eef2ec;
  padding-bottom: 6px;
  margin-bottom: 10px;
}
.fp-tag {
  display: inline-block;
  font-size: 11px;
  color: #0f6e56;
  background: #e1f5ee;
  border-radius: 6px;
  padding: 1px 6px;
  margin-left: 6px;
}
.fp-tag--ghost {
  background: #f1efe8;
  color: #5f5e5a;
}
.fp-sec-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}
.fp-sec-head .fp-sec-title {
  margin-bottom: 0;
}
.fp-mini--map {
  margin-left: auto;
  background: #e7f0fb;
  color: #2b6cb0;
  border-color: #b8d4f0;
}
.fp-parcel__head {
  display: flex;
  align-items: center;
  gap: 6px;
}
.fp-parcel__head b {
  font-size: 14px;
}
.fp-detail {
  padding-bottom: 24px;
}
.fp-member,
.fp-parcel {
  border-top: 1px dashed #eef2ec;
  padding: 10px 0;
}
.fp-member:first-of-type,
.fp-parcel:first-of-type {
  border-top: none;
}
.fp-member__head {
  display: flex;
  align-items: center;
  font-size: 14px;
}
.fp-member__idno {
  margin-left: auto;
  font-size: 12px;
  color: #7a8a7e;
}
.fp-member__meta {
  font-size: 12px;
  color: #7a8a7e;
  margin-top: 4px;
}
.fp-field-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}
.fp-mini {
  font-size: 11px;
  color: #0f6e56;
  background: #eaf3ef;
  border: 1px solid #cfe6db;
  border-radius: 12px;
  padding: 3px 10px;
  cursor: pointer;
}
.fp-mini--active {
  color: #ba7517;
  background: #faeeda;
  border-color: #efc98a;
}
.fp-mask {
  position: fixed;
  inset: 0;
  background: rgba(20, 40, 30, 0.45);
  z-index: 45;
  display: flex;
  align-items: flex-end;
  justify-content: center;
}
.fp-edit {
  position: fixed;
  left: 0;
  right: 0;
  bottom: 0;
  z-index: 50;
  max-width: 520px;
  margin: 0 auto;
  background: #fff;
  border-radius: 16px 16px 0 0;
  padding: 14px 16px calc(18px + env(safe-area-inset-bottom));
  box-shadow: 0 -4px 24px rgba(31, 54, 38, 0.18);
  max-height: 82vh;
  overflow-y: auto;
  box-sizing: border-box;
}
.fp-edit__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}
.fp-edit__close {
  border: none;
  background: none;
  font-size: 18px;
  color: #7a8a7e;
  cursor: pointer;
  padding: 2px 6px;
}
.fp-edit__title {
  font-size: 15px;
  font-weight: 600;
}
.fp-edit__old {
  font-size: 12px;
  color: #7a8a7e;
  margin: 6px 0 12px;
}
.fp-pending {
  background: #f4faf6;
  border: 1px solid #cfe5da;
  border-radius: 12px;
  padding: 10px 12px;
  margin-bottom: 10px;
}
.fp-pending__value {
  font-size: 14px;
  font-weight: 600;
  color: #1e3a2f;
  word-break: break-all;
}
.fp-pending__reason {
  margin-top: 6px;
  font-size: 13px;
  color: #5d6b60;
}
.fp-input,
.fp-textarea {
  width: 100%;
  box-sizing: border-box;
  border: 1px solid #d5ddd4;
  border-radius: 10px;
  padding: 10px 12px;
  font-size: 14px;
  margin-bottom: 10px;
  font-family: inherit;
}
.fp-textarea {
  min-height: 72px;
  resize: vertical;
}
.fp-evidence-label {
  display: block;
  font-size: 12px;
  color: #7a8a7e;
  margin-bottom: 8px;
}
.fp-evidence-preview {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}
.fp-evidence-chip {
  font-size: 11px;
  background: #f1efe8;
  border-radius: 8px;
  padding: 3px 8px;
  color: #5f5e5a;
  max-width: 180px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.fp-correction {
  border-top: 1px dashed #eef2ec;
  padding: 10px 0;
  font-size: 13px;
}
.fp-correction:first-of-type {
  border-top: none;
}
.fp-correction__field {
  font-weight: 600;
}
.fp-correction--link {
  cursor: pointer;
}
.fp-correction--link:active {
  background: #eef5f1;
}
.fp-correction__go {
  font-weight: 400;
  font-size: 12px;
  color: #1d72d2;
  margin-left: 6px;
}
.fp-correction__body {
  color: #5d6b60;
  margin: 4px 0;
  word-break: break-all;
}
.fp-correction__status {
  font-size: 12px;
}
.fp-correction__status--accepted {
  color: #0f6e56;
}
.fp-correction__status--rejected {
  color: #a32d2d;
}
.fp-correction__status--pending {
  color: #ba7517;
}
.fp-foot {
  text-align: center;
  margin-top: 18px;
}
.fp-toast {
  position: fixed;
  left: 50%;
  bottom: 56px;
  transform: translateX(-50%);
  background: rgba(30, 40, 33, 0.92);
  color: #fff;
  font-size: 13px;
  border-radius: 10px;
  padding: 10px 16px;
  max-width: 86vw;
  text-align: center;
  z-index: 99;
}
</style>
