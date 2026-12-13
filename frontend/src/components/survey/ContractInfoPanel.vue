<template>
  <div class="contract-info-panel">
    <!-- 加载中 -->
    <el-skeleton v-if="loading" :rows="6" animated />

    <!-- 无合同 -->
    <el-empty v-else-if="!contracts.length" description="该承包方暂无关联合同" />

    <!-- 合同信息 -->
    <div v-else class="contract-content">
      <!-- 合同版本切换：现行延包合同 / 历史合同 / 上次承包合同 -->
      <div class="contract-switch">
        <span class="switch-label">合同版本</span>
        <el-radio-group v-model="activeCode" size="small">
          <el-radio-button v-for="item in contracts" :key="item.cbhtbm" :value="item.cbhtbm">
            {{ contractOptionLabel(item) }}
          </el-radio-button>
        </el-radio-group>
        <el-tag
          v-if="activeContract"
          :type="activeContract.contractStatus === 'active' ? 'success' : 'info'"
          size="small"
          effect="plain"
        >
          {{ activeContract.contractStatusText }}
        </el-tag>
      </div>

      <!-- 合同基本信息栏 -->
      <div class="contract-summary">
        <el-descriptions v-loading="detailLoading" :column="4" border size="small">
          <el-descriptions-item label="合同编码">{{ activeContract?.cbhtbm || "-" }}</el-descriptions-item>
          <el-descriptions-item label="合同类型">{{ activeContract?.contractSourceText || "-" }}</el-descriptions-item>
          <el-descriptions-item label="上一份合同">{{ activeContract?.ycbhtbm || "-" }}</el-descriptions-item>
          <el-descriptions-item label="承包方式">{{ cbfsLabel }}</el-descriptions-item>
          <el-descriptions-item label="地块总数">{{ activeContract?.cbdkzs ?? "-" }}</el-descriptions-item>
          <el-descriptions-item label="签订日期">{{ activeContract?.qdsj || "-" }}</el-descriptions-item>
          <el-descriptions-item label="承包期限起">{{ activeContract?.cbqxq || "（空，待填）" }}</el-descriptions-item>
          <el-descriptions-item label="承包期限止">{{ activeContract?.cbqxz || "（空，待填）" }}</el-descriptions-item>
          <el-descriptions-item label="合同总面积(㎡)">{{ formatNumber(activeContract?.htzmj) }}</el-descriptions-item>
          <el-descriptions-item label="合同总面积(亩)">{{ formatNumber(activeContract?.htzmjm) }}</el-descriptions-item>
          <el-descriptions-item label="生成人">{{ activeContract?.generatedBy || "-" }}</el-descriptions-item>
          <el-descriptions-item label="生成时间">{{ generatedAtText }}</el-descriptions-item>
        </el-descriptions>
      </div>

      <!-- 操作工具栏 -->
      <div class="contract-toolbar">
        <el-button type="primary" @click="handlePrint">
          <el-icon><Printer /></el-icon>
          打印合同
        </el-button>
        <el-button
          v-if="canManage"
          type="warning"
          plain
          :disabled="!canGenerate"
          @click="openGenerateDialog"
        >
          <el-icon><DocumentAdd /></el-icon>
          {{ hasGeneratedContract ? "重新生成" : "合同生成" }}
        </el-button>
        <el-tooltip
          :content="hasGeneratedContract ? '导出现行延包合同 Word' : '尚未生成延包合同'"
          placement="top"
        >
          <el-button
            type="primary"
            plain
            :disabled="!hasGeneratedContract"
            :loading="exportingContract"
            @click="handleExportContract"
          >
            <el-icon><Download /></el-icon>
            导出合同
          </el-button>
        </el-tooltip>
        <el-upload
          ref="uploadRef"
          v-if="canManage"
          :show-file-list="false"
          :before-upload="beforeUpload"
          :http-request="handleUpload"
          accept=".pdf,.jpg,.jpeg,.png"
        >
          <el-button type="success">
            <el-icon><Upload /></el-icon>
            上传合同附件
          </el-button>
        </el-upload>
        <span v-if="generateHint" class="toolbar-hint">{{ generateHint }}</span>
      </div>

      <!-- 电子合同预览 / 合同附件 -->
      <el-tabs v-model="contractTab" class="contract-view-tabs">
        <el-tab-pane label="电子合同" name="preview">
          <div class="contract-preview-wrapper">
            <div ref="previewWrapRef" class="contract-preview-fit">
              <iframe
                ref="previewFrameRef"
                :srcdoc="previewHtml"
                class="contract-iframe"
                frameborder="0"
                title="合同预览"
                @load="onPreviewFrameLoad"
              />
            </div>
          </div>
        </el-tab-pane>
        <el-tab-pane :label="`合同附件（${attachments.length}）`" name="attachments">
          <el-table :data="attachments" border size="small" v-loading="attLoading">
            <el-table-column prop="originalName" label="文件名" min-width="200" />
            <el-table-column prop="category" label="类别" width="100">
              <template #default="{ row }">
                <el-tag size="small">{{ row.category }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="description" label="描述" min-width="150" show-overflow-tooltip />
            <el-table-column label="上传时间" width="170">
              <template #default="{ row }">{{ row.createdAt?.slice(0, 16) }}</template>
            </el-table-column>
            <el-table-column label="操作" width="140" fixed="right">
              <template #default="{ row }">
                <el-button link type="primary" size="small" @click="handleDownload(row.id)">下载</el-button>
                <el-button link type="danger" size="small" @click="handleDelete(row.id)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>
      </el-tabs>
    </div>

    <!-- 生成延包合同：与承包合同管理页共用同一对话框组件（单户模式） -->
    <SurveyContractGenerateDialog
      ref="generateDialog"
      :batch-id="batchId"
      :batch-status="batchStatus"
      @completed="onGenerateCompleted"
    />
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { DocumentAdd, Download, Printer, Upload } from "@element-plus/icons-vue";
import SurveyContractGenerateDialog from "./SurveyContractGenerateDialog.vue";
import {
  exportSurveyContractDocx,
  fetchSurveyContractDetail,
  fetchSurveyContracts,
  fetchSurveyPhase2,
  printSurveyContract,
  uploadSurveyAttachment,
  downloadSurveyAttachment,
  deleteSurveyAttachment,
} from "../../api/survey";

const props = defineProps({
  batchId: { type: Number, required: true },
  contractorUid: { type: String, required: true },
  canManage: { type: Boolean, default: false },
  batchStatus: { type: String, default: "active" },
});

const CBFS_OPTIONS = {
  "001": "家庭承包",
  "002": "其他方式承包",
  "003": "招标",
  "004": "拍卖",
  "005": "公开协商",
};

const loading = ref(false);
const detailLoading = ref(false);
const catalog = ref({ contracts: [], currentCode: null, originalCode: null, defaultTermStart: null, defaultYears: 30 });
const activeCode = ref(null);
const detail = ref(null);
const detailCache = ref({});
const contractTab = ref("preview");
const attachments = ref([]);
const attLoading = ref(false);
const uploadRef = ref(null);

const generateDialog = ref(null);

const contracts = computed(() => catalog.value.contracts || []);
const activeContract = computed(() => contracts.value.find((item) => item.cbhtbm === activeCode.value) || null);
const cbfsLabel = computed(() => CBFS_OPTIONS[activeContract.value?.cbfs] || activeContract.value?.cbfs || "-");
const generatedAtText = computed(() => (activeContract.value?.generatedAt || "").slice(0, 19).replace("T", " ") || "-");
// 批次已结束不能生成；调查结果确认后仍允许生成（延包合同是调查完成后的下一环节）
const canGenerate = computed(() => props.canManage && props.batchStatus !== "finished");
// 是否已生成延包合同（catalog.currentCode = 现行延包合同编码；导入的二轮现行合同不算）
const hasGeneratedContract = computed(() => Boolean(catalog.value.currentCode));
const exportingContract = ref(false);
const generateHint = computed(() => {
  if (!props.canManage) return "";
  if (props.batchStatus === "finished") return "（批次已结束，不能生成合同）";
  return "";
});

function contractOptionLabel(item) {
  const kind = item.contractSourceText || "合同";
  const status = item.contractStatusText || "";
  return `${kind}·${status}`;
}

function formatNumber(value) {
  if (value === null || value === undefined || value === "") return "-";
  return Number(value).toFixed(2);
}

// 生成延包合同：表单与提交逻辑都在共用对话框里（单户模式）
function openGenerateDialog() {
  generateDialog.value?.open({
    contractors: [{ contractorUid: props.contractorUid }],
  });
}

function onGenerateCompleted({ successCount, lastCode }) {
  if (successCount > 0) {
    loadContracts(lastCode);
    loadAttachments();
  }
}

async function loadContracts(preferCode) {
  if (!props.batchId || !props.contractorUid) return;
  loading.value = true;
  try {
    const { data } = await fetchSurveyContracts(props.batchId, props.contractorUid);
    catalog.value = data.data || { contracts: [] };
    const fallback =
      catalog.value.currentCode ||
      catalog.value.originalCode ||
      (catalog.value.contracts || [])[0]?.cbhtbm ||
      null;
    activeCode.value = preferCode || fallback;
    detailCache.value = {};
    await loadDetail();
  } catch {
    catalog.value = { contracts: [] };
    activeCode.value = null;
    detail.value = null;
  } finally {
    loading.value = false;
  }
}

async function loadDetail() {
  if (!activeCode.value) {
    detail.value = null;
    return;
  }
  const cached = detailCache.value[activeCode.value];
  if (cached) {
    detail.value = cached;
    return;
  }
  detailLoading.value = true;
  try {
    const { data } = await fetchSurveyContractDetail(props.batchId, props.contractorUid, activeCode.value);
    detail.value = data.data;
    detailCache.value = { ...detailCache.value, [activeCode.value]: data.data };
  } catch {
    detail.value = null;
  } finally {
    detailLoading.value = false;
  }
}

async function loadAttachments() {
  attLoading.value = true;
  try {
    const { data } = await fetchSurveyPhase2(props.batchId, props.contractorUid);
    attachments.value = (data.data?.attachments || []).filter((item) => item.category === "contract");
  } catch {
    attachments.value = [];
  } finally {
    attLoading.value = false;
  }
}

// blob 形式的错误响应里抠出 detail（axios 对 blob 响应的报错不会自动解析 JSON）
async function extractExportError(error) {
  const body = error?.response?.data;
  if (body instanceof Blob) {
    try {
      const parsed = JSON.parse(await body.text());
      return parsed?.detail || "导出合同失败";
    } catch { /* 非 JSON 错误体 */ }
  }
  return error?.response?.data?.detail || "导出合同失败";
}

// 导出现行延包合同 Word（后端只认本平台生成的延包合同，未生成返回 404）
async function handleExportContract() {
  if (!catalog.value.currentCode) {
    ElMessage.warning("该承包户尚未生成延包合同");
    return;
  }
  exportingContract.value = true;
  try {
    const { data } = await exportSurveyContractDocx(props.batchId, props.contractorUid, {
      timeout: 120000,
    });
    const url = URL.createObjectURL(data);
    const link = document.createElement("a");
    link.href = url;
    link.download = "农村土地（耕地）承包合同.docx";
    link.click();
    URL.revokeObjectURL(url);
  } catch (error) {
    ElMessage.error(await extractExportError(error));
  } finally {
    exportingContract.value = false;
  }
}

async function handlePrint() {
  try {
    let html = detail.value?.renderedHtml;
    if (!html) {
      const { data } = await printSurveyContract(props.batchId, props.contractorUid, activeCode.value);
      html = data;
    }
    if (!html) {
      ElMessage.warning("暂无可打印的合同内容");
      return;
    }
    const win = window.open("", "_blank", "width=900,height=700");
    if (win) {
      win.document.write(html);
      win.document.close();
      setTimeout(() => win.print(), 500);
    }
  } catch {
    ElMessage.error("打印合同失败");
  }
}

async function beforeUpload(file) {
  const isValid = ["application/pdf", "image/jpeg", "image/png"].includes(file.type);
  if (!isValid) {
    ElMessage.error("仅支持 PDF、JPG、PNG 格式");
  }
  return isValid;
}

async function handleUpload({ file }) {
  const formData = new FormData();
  formData.append("category", "contract");
  formData.append("description", file.name);
  formData.append("file", file);
  try {
    await uploadSurveyAttachment(props.batchId, props.contractorUid, formData);
    ElMessage.success("上传成功");
    await loadAttachments();
  } catch {
    ElMessage.error("上传失败");
  }
}

async function handleDownload(attId) {
  try {
    const { data } = await downloadSurveyAttachment(attId);
    const url = window.URL.createObjectURL(new Blob([data]));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = "";
    anchor.click();
    window.URL.revokeObjectURL(url);
  } catch {
    ElMessage.error("下载失败");
  }
}

async function handleDelete(attId) {
  try {
    await ElMessageBox.confirm("确定要删除此附件吗？", "确认删除", { type: "warning" });
    await deleteSurveyAttachment(attId);
    ElMessage.success("已删除");
    await loadAttachments();
  } catch {
    // cancelled
  }
}

// 电子合同预览：在渲染好的合同 HTML 末尾注入一段仅「屏幕预览」生效的适配样式。
// 合同母版是 A4 固定版式（页宽 210mm ≈ 794px、每页 min-height 297mm），
// 塞进弹窗预览 iframe 会出现一条贯穿预览框的超长滚动条；注入的 @media screen
// 把页宽改为自适应、去掉每页大块留白与阴影，让内容流式排版。
// ⚠️ 不直接改 contract.html 母版：模板解析链「镇变体 → 县变体 → 默认母版」里
// print_template_overrides 表的区域变体优先于母版文件，改母版对已建变体的区域不生效；
// 且打印走 window.open 新窗口（非 iframe），注入样式天然不影响打印输出。
const PREVIEW_SCREEN_CSS = `
@media screen {
  .page,
  .page.landscape {
    width: 100%;
    min-height: 0;
    margin: 0 0 10px 0;
    box-shadow: none;
    page-break-after: auto;
  }
  .cover { padding: 18mm 17mm; }
  .cover-title { margin-top: 40mm; }
  .cover-org { bottom: 30mm; }
}`;

const previewHtml = computed(() => {
  const html = detail.value?.renderedHtml;
  if (!html) return "";
  return html.includes("</body>")
    ? html.replace("</body>", `<style>${PREVIEW_SCREEN_CSS}</style></body>`)
    : `${html}<style>${PREVIEW_SCREEN_CSS}</style>`;
});

// 「缩放到适合」：合同内容（794px 版心）等比缩放进预览框，iframe 内部与弹窗层
// 都不出现滚动条。预览框高度由外层 flex 契约撑满剩余高度，这里只负责把内容
// 缩进去：先按宽度缩放（表格不裁切），若缩放后内容仍高过预览框（整体缩放比 <1），
// 改用「整份塞进一框」的整体缩放；窗口尺寸变化时由 ResizeObserver 重算。
const PREVIEW_FIT_CSS = `
<style id="contract-fit-style">
html, body { overflow: hidden; }
#contract-fit-wrap {
  width: 794px;
  transform-origin: 0 0;
  margin: 0 auto;
  padding-bottom: 12px;
}
</style>`;

const previewWrapRef = ref(null);
const previewFrameRef = ref(null);
let previewResizeObserver = null;

const applyFit = () => {
  const wrapEl = previewWrapRef.value;
  const iframe = previewFrameRef.value;
  const ird = iframe?.contentDocument;
  if (!wrapEl || !iframe || !ird) return;
  const wrap = ird.getElementById("contract-fit-wrap");
  if (!wrap) return;
  const boxW = wrapEl.clientWidth;
  if (!boxW) return;
  // 以未缩放状态量内容尺寸
  wrap.style.transform = "";
  iframe.style.height = "";
  const cw = Math.max(wrap.scrollWidth, 794);
  const ch = wrap.scrollHeight;
  // 宽度方向缩放：把版心（794px）缩到预览框宽，表格不裁切、不出横向滚动条。
  // 高度不做「整份塞进小框」的极端缩放（会把字缩成几像素），iframe 高度跟随
  // 内容视觉高度自然展开，竖向翻页交给弹窗层唯一滚动条。
  const scale = Math.min(boxW / cw, 1);
  wrap.style.transform = `scale(${scale})`;
  iframe.style.height = `${Math.ceil(ch * scale)}px`;
};

const onPreviewFrameLoad = () => {
  const iframe = previewFrameRef.value;
  const ird = iframe?.contentDocument;
  if (!ird || !ird.body) return;
  if (!ird.getElementById("contract-fit-style")) {
    ird.head.insertAdjacentHTML("beforeend", PREVIEW_FIT_CSS);
  }
  if (!ird.getElementById("contract-fit-wrap")) {
    const wrap = ird.createElement("div");
    wrap.id = "contract-fit-wrap";
    while (ird.body.firstChild) wrap.appendChild(ird.body.firstChild);
    ird.body.appendChild(wrap);
  }
  applyFit();
};

onMounted(() => {
  previewResizeObserver = new ResizeObserver(() => requestAnimationFrame(applyFit));
  if (previewWrapRef.value) previewResizeObserver.observe(previewWrapRef.value);
});

onBeforeUnmount(() => {
  previewResizeObserver?.disconnect();
});

watch(
  () => [props.contractorUid, props.batchId, () => detail.value?.cbhtbm],
  () => {
    // 合同数据/承包方变化后 iframe 会重新 load，这里再兜底一次重算
    requestAnimationFrame(applyFit);
  }
);

watch(
  () => [props.batchId, props.contractorUid],
  () => {
    loadContracts();
    loadAttachments();
  },
  { immediate: true }
);

watch(activeCode, () => {
  loadDetail();
});
</script>

<style scoped>
.contract-info-panel {
  /* 面板高度跟随弹窗固定高度布局（见 ContractorResultDialog 三层高度契约）：
     有合同信息时整体 flex 列布局；合同预览按内容自然高度展开，
     超高时由弹窗层唯一滚动条（.survey-panel-body）翻页，面板自身不产生滚动条。 */
  height: 100%;
  min-height: 300px;
  display: flex;
  flex-direction: column;
  overflow: visible;
  overscroll-behavior: contain;
}

/* 极矮视口兜底：表单+预览实在放不下时退回面板整体滚动（默认收紧、异常放开） */
@media (max-height: 699px) {
  .contract-info-panel {
    overflow-y: auto;
  }
}
.contract-switch {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
  flex: 0 0 auto;
  flex-wrap: wrap;
}
.switch-label {
  font-size: 13px;
  color: #606266;
}
.contract-content {
  /* 有合同信息时占满面板剩余高度，让预览区能 flex 撑满；
     极矮视口（面板整体滚动兜底）下退回自然高度 */
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.contract-summary {
  margin-bottom: 12px;
  flex: 0 0 auto;
}
.contract-toolbar {
  display: flex;
  flex: 0 0 auto;
  gap: 8px;
  align-items: center;
  margin-bottom: 12px;
}
.toolbar-hint {
  font-size: 12px;
  color: #909399;
}
.contract-view-tabs {
  margin-top: 4px;
  /* 页签+内容区不被压缩（flex-shrink:0）：预览区按 iframe 内容自然高度展开，
     超高时由弹窗层唯一滚动条（.survey-panel-body）翻页 */
  flex: 0 0 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

:deep(.contract-view-tabs .el-tabs__content) {
  flex: 0 0 auto;
  min-height: 0;
}

:deep(.contract-view-tabs .el-tab-pane) {
  height: auto;
  /* el-tab-pane 默认 display:block，子元素的 flex 撑满会失效；变回 flex 列容器
     让 .contract-preview-wrapper 按内容自然布局 */
  display: flex;
  flex-direction: column;
}
.contract-preview-wrapper {
  width: 100%;
  /* 预览区高度 = iframe 内容自然高度，不限高，避免 iframe 内部出现滚动条 */
  flex: 0 0 auto;
  min-height: 120px;
  border: 1px solid #ebeef5;
  border-radius: 4px;
  overflow: hidden;
  display: flex;
}

/* 「缩放到适合」容器：高度随 iframe 内容自然展开，宽度方向把版心缩到框宽 */
.contract-preview-fit {
  flex: 0 0 auto;
  width: 100%;
  min-height: 0;
  overflow: hidden;
}

@media (max-height: 699px) {
  .contract-view-tabs {
    flex: none;
    min-height: auto;
    display: block;
  }

  :deep(.contract-view-tabs .el-tab-pane) {
    height: auto;
  }

  .contract-preview-wrapper {
    flex: none;
    height: auto;
  }
}
.contract-iframe {
  flex: 1 1 auto;
  width: 100%;
  height: 100%;
  border: none;
  /* 缩放到适合后 iframe 内容完整落在框内，不再需要内部滚动 */
  overflow: hidden;
}

@media (max-height: 699px) {
  .contract-preview-fit {
    flex: none;
    min-height: 240px;
    overflow: hidden;
  }
}
.read-only-text {
  font-size: 13px;
  color: #606266;
}
.read-only-text.warn {
  color: #e6a23c;
}
</style>
