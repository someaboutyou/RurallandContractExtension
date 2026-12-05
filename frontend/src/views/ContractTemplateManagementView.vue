<template>
  <div class="contract-template-page">
    <el-empty v-if="!canManage" description="当前账号暂无权限访问打印模板管理模块。" />

    <template v-else>
      <div class="template-page-body">
        <!-- 左侧：模板清单（按分组折叠） -->
        <aside class="template-list-pane">
          <div class="pane-title">打印模板</div>
          <el-input
            v-model="filterText"
            class="template-filter"
            placeholder="搜索模板"
            clearable
          />
          <div v-loading="listLoading" class="template-list-scroll">
            <div v-for="group in filteredGroups" :key="group.name" class="template-group">
              <div class="template-group-name">{{ group.name }}</div>
              <div
                v-for="item in group.items"
                :key="item.key"
                class="template-list-item"
                :class="{ active: item.key === selectedKey, missing: !item.available }"
                @click="selectTemplate(item)"
              >
                <span class="template-item-title">{{ item.title }}</span>
                <span class="template-item-tags">
                  <el-tag v-if="item.overrideCount" type="warning" effect="plain" size="small">
                    {{ item.overrideCount }}个区域
                  </el-tag>
                  <el-tag v-if="!item.available" type="danger" effect="plain" size="small">缺失</el-tag>
                </span>
              </div>
            </div>
            <el-empty
              v-if="!listLoading && !filteredGroups.length"
              description="没有匹配的模板"
              :image-size="60"
            />
          </div>
        </aside>

        <!-- 右侧：查看 / 编辑 -->
        <section class="template-editor-pane">
          <div class="editor-toolbar">
            <div>
              <div class="editor-title">{{ currentTitle }}</div>
              <div class="editor-meta">
                {{ templateMeta.name || expectedFileName }}
                <template v-if="templateMeta.updatedAt">
                  · 最后更新：{{ formatDateTime(templateMeta.updatedAt) }} · {{ formatSize(templateMeta.size) }}
                </template>
              </div>
              <div class="scope-row">
                <span class="scope-label">适用范围</span>
                <el-select
                  v-model="selectedScope"
                  class="scope-select"
                  size="small"
                  :loading="scopeLoading"
                  :disabled="currentSharedMaster"
                  @change="loadTemplate"
                >
                  <el-option label="默认模板（随包分发）" value="" />
                  <el-option-group
                    v-for="county in scopeGroups"
                    :key="county.value"
                    :label="county.label"
                  >
                    <el-option :value="county.value" :label="county.label" />
                    <el-option
                      v-for="town in county.children"
                      :key="town.value"
                      :value="town.value"
                      :label="town.label"
                    />
                  </el-option-group>
                </el-select>
                <el-tag v-if="hitText" :type="hitTagType" effect="plain" size="small">
                  {{ hitText }}
                </el-tag>
                <el-button
                  v-if="canDeleteVariant"
                  size="small"
                  type="danger"
                  plain
                  :loading="deletingVariant"
                  @click="handleDeleteVariant"
                >
                  删除本级定制
                </el-button>
                <span v-if="currentSharedMaster" class="shared-master-hint">
                  三张调查表共用同一母版，打印按「地籍调查表模板（全册）」条目解析定制；如需定制请切换到该条目
                </span>
              </div>
            </div>
            <div class="template-actions">
              <el-button :loading="loading" @click="loadTemplate">重新载入</el-button>
              <el-button
                :disabled="templateMissing"
                :loading="previewing"
                plain
                type="primary"
                @click="handlePreview"
              >
                预览
              </el-button>
              <el-button
                v-if="!isFarmerPoster"
                :disabled="templateMissing"
                :loading="downloading"
                plain
                type="warning"
                @click="handleDownloadBlankWord"
              >
                下载空白Word
              </el-button>
              <el-button
                v-if="isFarmerPoster"
                :disabled="templateMissing"
                :loading="printingPoster"
                plain
                type="warning"
                @click="handlePrintPoster"
              >
                打印海报
              </el-button>
              <span v-if="isFarmerPoster" class="poster-url-hint">
                二维码指向：{{ portalUrl || "…" }}
                <template v-if="!portalUrlFromDict">（字典 app_download 未配置外网 ip，暂用本机地址，农户手机可能打不开）</template>
              </span>
              <el-button :disabled="templateMissing" :loading="saving" type="success" @click="handleSave">
                保存模板
              </el-button>
            </div>
          </div>

          <el-alert
            v-if="templateMissing"
            class="template-alert"
            type="warning"
            show-icon
            :closable="false"
            :title="`${currentTitle}文件不存在。请后续将 ${expectedFileName} 补充到 backend/app/templates 后再编辑。`"
          />
          <el-alert
            v-else
            class="template-alert"
            type="info"
            show-icon
            :closable="false"
            title="保存前会校验 Jinja 语法并用样例数据试渲染；区域变体保存到数据库（升级不覆盖），默认模板保存到模板文件。「下载空白Word」按当前适用范围解析出的模板以空白上下文渲染导出。"
          />
          <el-alert
            v-if="currentItem?.note"
            class="template-alert"
            type="warning"
            show-icon
            :closable="false"
            :title="currentItem.note"
          />

          <div class="editor-workspace">
            <div class="pane-head">
              <span>HTML / Jinja 模板</span>
              <span>{{ editorContent.length }} 字符</span>
            </div>
            <el-input
              v-model="editorContent"
              class="template-editor"
              type="textarea"
              resize="none"
              spellcheck="false"
              :disabled="templateMissing"
              :placeholder="templateMissing ? '模板文件补充后可在这里编辑' : `请输入${currentTitle} HTML`"
            />
          </div>
        </section>
      </div>

      <!-- 预览：点击「预览」后以弹窗展示 -->
      <el-dialog
        v-model="previewVisible"
        :title="`${currentTitle}预览`"
        width="90%"
        top="4vh"
        destroy-on-close
        class="template-preview-dialog"
      >
        <div v-loading="previewing" class="template-preview-frame">
          <iframe v-if="previewHtml" :srcdoc="previewHtml" :title="`${currentTitle}预览`" frameborder="0" />
          <el-empty v-else description="暂无预览内容" />
        </div>
      </el-dialog>
    </template>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import qrcode from "qrcode-generator";

import {
  deleteTemplateOverride,
  downloadBlankTemplateWord,
  fetchContractTemplate,
  fetchPrintTemplates,
  previewContractTemplate,
  saveTemplateOverride,
  updateContractTemplate,
} from "../api/contractTemplate";
import { fetchRegionTree } from "../api/region";
import { fetchFarmerPortalUrl } from "../api/system";
import { useAuthStore } from "../stores/auth";

const DEFAULT_KEY = "contract";
// 农户扫码海报：二维码占位符由前端注入（后端无二维码库），空白Word 不适用
const FARMER_POSTER_KEY = "farmer-qr-poster";
const isFarmerPoster = computed(() => selectedKey.value === FARMER_POSTER_KEY);

// 农户门户二维码地址：来自字典 app_download 的外网 ip/port（部署地址可能是映射的，
// 本机 location.origin 对农户手机不可达）。ip 未配置时回退本机地址并提示。
const portalUrl = ref("");
const portalUrlFromDict = ref(false);

async function refreshPortalUrl() {
  try {
    const { data } = await fetchFarmerPortalUrl();
    const url = data?.data?.url || null;
    if (url) {
      portalUrl.value = url;
      portalUrlFromDict.value = true;
      return;
    }
  } catch {
    /* 回退本机地址 */
  }
  portalUrl.value = `${window.location.origin}/p`;
  portalUrlFromDict.value = false;
}

function buildPortalQrDataUrl() {
  const url = portalUrl.value || `${window.location.origin}/p`;
  const qr = qrcode(0, "M");
  qr.addData(url);
  qr.make();
  return { url, dataUrl: qr.createDataURL(8, 4) };
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

function injectFarmerPosterQr(html) {
  if (!html || !html.includes("__FARMER_PORTAL_")) return html;
  const { url, dataUrl } = buildPortalQrDataUrl();
  return html.split("__FARMER_PORTAL_QR__").join(dataUrl).split("__FARMER_PORTAL_URL__").join(escapeHtml(url));
}

const authStore = useAuthStore();
const canManage = computed(() => authStore.hasAnyPermission(["contract_templates.manage"]));

// ── 左侧清单 ──
const listLoading = ref(false);
const templateList = ref([]);
const filterText = ref("");
const selectedKey = ref(DEFAULT_KEY);

const filteredGroups = computed(() => {
  const keyword = filterText.value.trim().toLowerCase();
  const buckets = new Map();
  for (const item of templateList.value) {
    if (keyword && !`${item.title} ${item.filename}`.toLowerCase().includes(keyword)) {
      continue;
    }
    const name = item.group || "其他";
    if (!buckets.has(name)) buckets.set(name, []);
    buckets.get(name).push(item);
  }
  return Array.from(buckets, ([name, items]) => ({ name, items }));
});

const currentItem = computed(
  () => templateList.value.find((item) => item.key === selectedKey.value) || null,
);
const currentTitle = computed(() => templateMeta.title || currentItem.value?.title || "模板");
const expectedFileName = computed(() => currentItem.value?.filename || "");

async function loadList() {
  listLoading.value = true;
  try {
    const { data } = await fetchPrintTemplates();
    templateList.value = data?.data || [];
    if (!templateList.value.some((item) => item.key === selectedKey.value)) {
      selectedKey.value = templateList.value[0]?.key || DEFAULT_KEY;
    }
  } catch {
    ElMessage.error("加载模板清单失败");
  } finally {
    listLoading.value = false;
  }
}

function selectTemplate(item) {
  if (!item?.available || item.key === selectedKey.value) return;
  previewHtml.value = "";
  selectedKey.value = item.key;
  // 共用母版条目（调查表三兄弟）不支持区域定制，切过来时清掉残留范围。
  if (item.sharedMaster) selectedScope.value = "";
  loadTemplate();
}

// ── 右侧编辑 ──
const loading = ref(false);
const saving = ref(false);
const previewing = ref(false);
const downloading = ref(false);
const templateMissing = ref(false);
const editorContent = ref("");
const previewHtml = ref("");
const previewVisible = ref(false);
const templateMeta = reactive({
  title: "",
  name: "",
  updatedAt: "",
  size: 0,
  hit: "",
  hitRegionCode: "",
  hitRegionName: "",
});

// ── 区域变体（模板多元化：镇码+key → 县码+key → 默认母版） ──
const selectedScope = ref("");          // ""=默认模板；否则为县/镇行政区代码
const scopeGroups = ref([]);            // 县（含镇 children）下拉分组
const scopeLoading = ref(false);
const deletingVariant = ref(false);

async function loadScopeOptions() {
  scopeLoading.value = true;
  try {
    const { data } = await fetchRegionTree("town");
    const groups = [];
    const walk = (nodes) => {
      for (const node of nodes || []) {
        if (node.level === "county") {
          groups.push({
            value: node.code,
            label: `县级 · ${node.name}（${node.code}）`,
            children: (node.children || [])
              .filter((child) => child.level === "town")
              .map((child) => ({
                value: child.code,
                label: `镇级 · ${child.name}（${child.code}）`,
              })),
          });
        } else if (node.children?.length) {
          walk(node.children);
        }
      }
    };
    walk(data?.data || []);
    scopeGroups.value = groups;
    // 选中区域已不在权限范围内时回落默认模板
    if (
      selectedScope.value &&
      !groups.some(
        (g) => g.value === selectedScope.value ||
          g.children.some((t) => t.value === selectedScope.value),
      )
    ) {
      selectedScope.value = "";
      loadTemplate();
    }
  } catch {
    /* 区域树加载失败不阻塞默认模板编辑 */
  } finally {
    scopeLoading.value = false;
  }
}

const hitText = computed(() => {
  if (!selectedScope.value) return "";
  if (!templateMeta.hit || templateMeta.hit === "default") {
    return "本级未定制 · 使用默认母版";
  }
  const levelText = templateMeta.hit === "county" ? "县级" : "镇级";
  if (templateMeta.hitRegionCode === selectedScope.value) {
    return `已定制（${levelText}）`;
  }
  return `本级未定制 · 命中${levelText}定制：${templateMeta.hitRegionName || templateMeta.hitRegionCode}`;
});
const hitTagType = computed(() =>
  templateMeta.hitRegionCode === selectedScope.value ? "success" : "info",
);
const canDeleteVariant = computed(
  () => !!selectedScope.value && templateMeta.hitRegionCode === selectedScope.value,
);
// 调查表三兄弟：共用母版，单表条目禁止区域定制（变体不会被业务打印消费）。
const currentSharedMaster = computed(() => !!currentItem.value?.sharedMaster);

onMounted(() => {
  refreshPortalUrl();
  if (canManage.value) {
    loadList();
    loadTemplate();
    loadScopeOptions();
  }
});

async function loadTemplate() {
  loading.value = true;
  templateMissing.value = false;
  try {
    const { data } = await fetchContractTemplate(
      selectedKey.value,
      selectedScope.value || undefined,
    );
    const item = data.data || {};
    templateMeta.title = item.title || currentItem.value?.title || "";
    templateMeta.name = item.name || expectedFileName.value;
    templateMeta.updatedAt = item.updatedAt || "";
    templateMeta.size = item.size || 0;
    templateMeta.hit = item.hit || "";
    templateMeta.hitRegionCode = item.hitRegionCode || "";
    templateMeta.hitRegionName = item.hitRegionName || "";
    editorContent.value = item.content || "";
  } catch (error) {
    templateMeta.title = currentItem.value?.title || "";
    templateMeta.name = expectedFileName.value;
    templateMeta.updatedAt = "";
    templateMeta.size = 0;
    templateMeta.hit = "";
    templateMeta.hitRegionCode = "";
    templateMeta.hitRegionName = "";
    editorContent.value = "";
    if (error.response?.status === 404) {
      templateMissing.value = true;
      ElMessage.warning(error.response?.data?.detail || `${currentTitle.value}文件不存在`);
    } else {
      ElMessage.error(error.response?.data?.detail || "读取打印模板失败");
    }
  } finally {
    loading.value = false;
  }
}

async function handlePreview() {
  previewing.value = true;
  previewVisible.value = true;
  if (isFarmerPoster.value) await refreshPortalUrl();
  try {
    const { data } = await previewContractTemplate(selectedKey.value, { content: editorContent.value });
    previewHtml.value = injectFarmerPosterQr(data.data?.renderedHtml || "");
  } catch (error) {
    previewVisible.value = false;
    ElMessage.error(error.response?.data?.detail || "模板预览失败");
  } finally {
    previewing.value = false;
  }
}

const printingPoster = ref(false);

async function handlePrintPoster() {
  // 海报打印：预览渲染 → 注入二维码 → 新窗口加载后调起打印（A4 竖版由模板 @page 控制）
  printingPoster.value = true;
  await refreshPortalUrl(); // 打印前重取，字典刚改过也能用到最新外网地址
  let win = null;
  try {
    const { data } = await previewContractTemplate(selectedKey.value, { content: editorContent.value });
    const html = injectFarmerPosterQr(data.data?.renderedHtml || "");
    win = window.open("", "_blank");
    if (!win) {
      ElMessage.error("浏览器拦截了打印窗口，请允许弹窗后重试");
      return;
    }
    win.document.open();
    win.document.write(html);
    win.document.close();
    let printed = false;
    const trigger = () => {
      if (printed || !win) return;
      printed = true;
      try {
        win.focus();
        win.print();
      } catch {
        /* 用户可手动 Ctrl+P */
      }
    };
    win.addEventListener("load", () => setTimeout(trigger, 400));
    setTimeout(trigger, 1500); // 兜底：load 事件丢失时也能调起
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || "海报打印失败");
  } finally {
    printingPoster.value = false;
  }
}

async function handleDownloadBlankWord() {
  downloading.value = true;
  try {
    const { data } = await downloadBlankTemplateWord(
      selectedKey.value,
      selectedScope.value || undefined,
    );
    const filename = `${currentTitle.value.replace(/模板$/, "")}.docx`;
    const url = URL.createObjectURL(data);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    ElMessage.success(`已下载空白 Word：${filename}`);
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || "下载空白 Word 失败");
  } finally {
    downloading.value = false;
  }
}

function scopeLabel(code) {
  for (const group of scopeGroups.value) {
    if (group.value === code) return group.label;
    const town = group.children.find((item) => item.value === code);
    if (town) return town.label;
  }
  return code;
}

async function handleSave() {
  // 共用母版条目（调查表三兄弟）不允许区域定制：业务打印按全册条目解析变体，
  // 单表条目的变体不会被消费 —— 强制走默认母版保存。
  const isVariant = !!selectedScope.value && !currentSharedMaster.value;
  const message = isVariant
    ? `保存后将作为「${scopeLabel(selectedScope.value)}」的定制模板，该区域打印/导出时优先使用（其他区域不受影响）。确定保存吗？`
    : `保存后会覆盖当前${currentTitle.value}的默认母版（随包分发的模板文件，升级时可能被覆盖），并影响所有未定制区域的打印预览。确定保存吗？`;
  try {
    await ElMessageBox.confirm(message, `保存${currentTitle.value}`, { type: "warning" });
  } catch {
    return;
  }

  saving.value = true;
  try {
    if (isVariant) {
      await saveTemplateOverride(selectedKey.value, selectedScope.value, {
        content: editorContent.value,
      });
      ElMessage.success(`已保存「${scopeLabel(selectedScope.value)}」定制模板`);
    } else {
      await updateContractTemplate(selectedKey.value, { content: editorContent.value });
      ElMessage.success("打印模板已保存");
    }
    await loadTemplate();
    loadList(); // 刷新左侧清单的区域定制数
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || "保存打印模板失败");
  } finally {
    saving.value = false;
  }
}

async function handleDeleteVariant() {
  try {
    await ElMessageBox.confirm(
      `删除后「${scopeLabel(selectedScope.value)}」将回落到上级/默认母版。确定删除吗？`,
      "删除区域定制",
      { type: "warning" },
    );
  } catch {
    return;
  }
  deletingVariant.value = true;
  try {
    await deleteTemplateOverride(selectedKey.value, selectedScope.value);
    ElMessage.success("已删除区域定制，该区域回落默认母版");
    await loadTemplate();
    loadList();
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || "删除区域定制失败");
  } finally {
    deletingVariant.value = false;
  }
}

function formatDateTime(value) {
  if (!value) return "-";
  return value.replace("T", " ").slice(0, 19);
}

function formatSize(value) {
  if (!value) return "0 B";
  if (value < 1024) return `${value} B`;
  return `${(value / 1024).toFixed(1)} KB`;
}
</script>

<style scoped>
.contract-template-page {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}

.template-page-body {
  display: flex;
  flex: 1 1 auto;
  gap: 12px;
  min-height: 0;
}

/* ── 左侧清单 ── */
.template-list-pane {
  display: flex;
  flex-direction: column;
  flex: 0 0 240px;
  min-width: 0;
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  background: var(--panel-strong);
  box-shadow: var(--shadow);
}

.pane-title {
  margin-bottom: 10px;
  font-size: 15px;
  font-weight: 700;
  color: var(--text);
}

.template-filter {
  margin-bottom: 10px;
}

.template-list-scroll {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
}

.template-group + .template-group {
  margin-top: 14px;
}

.template-group-name {
  margin-bottom: 6px;
  padding-left: 8px;
  border-left: 3px solid var(--accent);
  color: var(--muted);
  font-size: 12px;
  font-weight: 700;
}

.template-list-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 4px;
  padding: 8px 10px;
  border-radius: var(--radius-md, 6px);
  cursor: pointer;
  color: var(--text);
  font-size: 13px;
}

.template-list-item:hover {
  background: var(--panel, rgba(0, 0, 0, 0.04));
}

.template-list-item.active {
  background: var(--el-color-primary-light-9, #ecf5ff);
  color: var(--el-color-primary, #409eff);
  font-weight: 700;
}

.template-list-item.missing {
  color: var(--el-color-danger, #f56c6c);
  cursor: not-allowed;
}

.template-item-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.template-item-tags {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.scope-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
}

.scope-label {
  flex-shrink: 0;
  color: var(--muted);
  font-size: 12px;
}

.scope-select {
  width: 300px;
}

.shared-master-hint {
  color: var(--muted);
  font-size: 12px;
  line-height: 1.4;
}

/* ── 右侧编辑 ── */
.template-editor-pane {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-width: 0;
}

.editor-toolbar {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.editor-title {
  font-size: 16px;
  font-weight: 700;
  color: var(--text);
}

.editor-meta {
  margin-top: 2px;
  color: var(--muted);
  font-size: 12px;
}

.template-actions {
  display: flex;
  flex-shrink: 0;
  gap: 0;
}

.poster-url-hint {
  margin-left: 12px;
  font-size: 12px;
  color: var(--muted, #8b9a8f);
}

.template-alert {
  margin-top: 10px;
}

.editor-workspace {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-height: 0;
  margin-top: 10px;
}

.pane-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px;
  border: 1px solid var(--line);
  border-bottom: 0;
  border-radius: var(--radius-lg) var(--radius-lg) 0 0;
  background: var(--panel-strong);
  color: var(--muted);
  font-size: 12px;
}

.template-editor {
  flex: 1 1 auto;
  min-height: 0;
}

.template-editor :deep(.el-textarea__inner) {
  height: 100%;
  font-family: Consolas, Monaco, monospace;
  font-size: 12px;
  line-height: 1.5;
  border-radius: 0 0 var(--radius-lg) var(--radius-lg);
}

/* ── 预览弹窗 ── */
.template-preview-frame {
  height: 76vh;
  overflow: auto;
  background: #f2f3f5;
}

.template-preview-frame iframe {
  display: block;
  width: 100%;
  min-height: 100%;
  border: 0;
}

@media (max-width: 900px) {
  .template-page-body {
    flex-direction: column;
  }

  .template-list-pane {
    flex: 0 0 auto;
    max-height: 200px;
  }
}
</style>
