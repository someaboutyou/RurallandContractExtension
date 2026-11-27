<template>
  <section class="panel table-page">
    <div class="toolbar">
      <div class="panel-title">数据导入</div>
      <div class="toolbar-actions">
        <el-input v-model="keyword" clearable placeholder="搜索批次号或名称" style="width: 220px" @keyup.enter="loadBatches" />
        <el-button plain @click="loadBatches">刷新</el-button>
        <el-button v-if="canManage" plain @click="issuerListImportVisible = true">发包方清单导入</el-button>
        <el-button v-if="canManage" plain @click="contractorListImportVisible = true">承包方清单导入</el-button>
        <el-button v-if="canManage" type="success" @click="openCreateDialog">新建导入批次</el-button>
      </div>
    </div>

    <div class="table-shell">
      <div class="table-scroll">
        <el-table v-loading="loading" :data="rows" border>
          <el-table-column prop="importNo" label="导入批次号" min-width="170" />
          <el-table-column prop="importName" label="导入名称" min-width="180" />
          <el-table-column prop="sourceName" label="最近文件" min-width="180" />
          <el-table-column prop="status" label="状态" min-width="120">
            <template #default="{ row }">
              <el-tag :type="row.status === 'success' ? 'success' : row.status === 'failed' ? 'danger' : 'warning'">
                {{ importStatusLabel(row.status) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="totalCount" label="总行数" min-width="90" />
          <el-table-column prop="successCount" label="成功" min-width="90" />
          <el-table-column prop="failedCount" label="失败" min-width="90" />
          <el-table-column prop="importedByName" label="导入人" min-width="120" />
          <el-table-column prop="createdAt" label="创建时间" min-width="180" />
          <el-table-column label="操作" fixed="right" min-width="220">
            <template #default="{ row }">
              <div class="table-actions">
                <el-button v-if="canManage" link type="primary" @click="openUploadDialog(row)">上传数据</el-button>
                <el-button link type="primary" @click="openRows(row)">行明细</el-button>
                <el-button link type="warning" @click="handleDownloadFailedRows(row)">失败行</el-button>
                <el-button v-if="canRollback(row)" link type="danger" @click="handleRollback(row)">回滚</el-button>
              </div>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </div>

    <div class="pagination-wrap">
      <el-pagination
        :current-page="page"
        :page-size="pageSize"
        :total="total"
        background
        layout="total, prev, pager, next"
        @current-change="handlePageChange"
      />
    </div>
  </section>

  <el-dialog v-model="createVisible" title="新建导入批次" width="620px">
    <el-form :model="form" label-position="top">
      <el-form-item label="导入名称">
        <el-input v-model="form.importName" placeholder="例如：存量承包方数据导入" />
      </el-form-item>
      <el-form-item label="数据提供单位">
        <el-input v-model="form.sourceOrg" placeholder="请输入数据来源单位" />
      </el-form-item>
      <el-form-item label="区域代码">
        <el-tree-select
          v-model="form.regionId"
          clearable
          filterable
          lazy
          check-strictly
          :data="regionTree"
          :props="regionTreeProps"
          :load="loadRegionNode"
          :filter-method="handleRegionFilter"
          node-key="id"
          placeholder="请选择导入区域"
          @change="handleRegionChange"
        />
      </el-form-item>
      <el-form-item label="备注">
        <el-input v-model="form.remark" type="textarea" :rows="3" />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="createVisible = false">取消</el-button>
      <el-button :loading="submitting" type="success" @click="handleCreate">保存</el-button>
    </template>
  </el-dialog>

  <el-dialog v-model="uploadVisible" :title="`上传数据 - ${activeBatch?.importName || ''}`" width="640px">
    <el-form label-position="top">
      <el-form-item label="数据格式">
        <el-radio-group v-model="uploadKind" :disabled="uploading">
          <el-radio value="gdb">GDB 数据包</el-radio>
          <el-radio value="gb_package">国标数据包</el-radio>
        </el-radio-group>
      </el-form-item>
      <el-alert
        v-if="uploadKind === 'gdb'"
        class="upload-tip"
        type="info"
        show-icon
        :closable="false"
        title="请上传包含 FileGDB（.gdb 目录）的 ZIP 压缩包，系统会自动导入 FBF、CBF、CBF_JTCY、CBDKXX、DK 图层。"
      />
      <el-alert
        v-else
        class="upload-tip"
        type="info"
        show-icon
        :closable="false"
      >
        <template #title>
          <div style="line-height:1.6;font-weight:normal;">
            请上传国标格式数据包的 ZIP 压缩包（权属数据 .mdb + 矢量数据 .shp，子目录内散放或打包均可，内嵌 zip 会忽略）。<br/>
            系统自动扫描包内全部 mdb 与矢量文件：标准包（单个权属库且 DK/JZD/JZX 齐全）直接导入；
            非标准包（如一个包内含多区域数据）会先列出发现的文件与配对方案，确认后再导入。
          </div>
        </template>
      </el-alert>
      <el-alert
        class="upload-tip"
        type="warning"
        show-icon
        :closable="false"
      >
        <template #title>
          <div style="font-weight:600;margin-bottom:4px;">区域占用提示（确认后才导入）</div>
          <div style="line-height:1.6;font-weight:normal;">
            上传时系统会检测同区域/上下级区域是否已有其他导入批次：有冲突会弹框提醒，
            点「继续导入」才入库，点「取消」不导入。<br/>
            同级不同镇的批次可各自导入（数据按权属编码落库互不覆盖）；
            上级与下级区域重复导入可能造成数据重复，请自行确认数据范围。
          </div>
        </template>
      </el-alert>
      <el-form-item :label="uploadKind === 'gdb' ? 'GDB ZIP 文件' : '国标包 ZIP 文件'">
        <input type="file" :accept="uploadAccept" :disabled="uploading" @change="handleFileChange" />
      </el-form-item>
      <div v-if="importProgress" class="import-progress">
        <div class="progress-meta">
          <span>{{ progressStatusLabel(importProgress.status) }}</span>
          <span>{{ importProgress.processedRows || 0 }}/{{ importProgress.totalRows || 0 }}</span>
        </div>
        <el-progress :percentage="Number(importProgress.percent || 0)" :status="progressBarStatus" />
        <div class="progress-message">{{ importProgress.message || importProgress.currentLayer || "" }}</div>
      </div>
    </el-form>
    <template #footer>
      <el-button @click="uploadVisible = false">关闭</el-button>
      <el-button v-if="canCancelImport" type="warning" plain @click="handleCancelImport">取消导入</el-button>
      <el-button :loading="uploading" :disabled="uploading" type="success" @click="handleUpload">上传并导入</el-button>
    </template>
  </el-dialog>

  <!-- 非标准国标包：发现清单确认对话框 -->
  <el-dialog v-model="inspectionVisible" title="确认数据包导入方式" width="820px">
    <el-alert
      class="upload-tip"
      type="warning"
      show-icon
      :closable="false"
      title="该数据包不是标准结构（标准 = 恰好 1 个权属 mdb 且 DK/JZD/JZX 三层齐全）。系统已自动扫描包内文件并完成配对，请核对以下导入方案。"
    />
    <el-alert
      v-if="inspectionConflict.length"
      class="upload-tip"
      type="error"
      show-icon
      :closable="false"
      :title="`检测到区域占用冲突：${inspectionConflict.join('；')}`"
    />
    <el-table :data="inspectionUnitRows" border size="small" max-height="360">
      <el-table-column prop="mdb" label="权属数据库（mdb）" min-width="200" show-overflow-tooltip />
      <el-table-column prop="regionCodesText" label="行政区码" width="100" />
      <el-table-column label="DK 地块" min-width="130" show-overflow-tooltip>
        <template #default="{ row }">
          <span v-if="row.layers.dk">{{ row.layers.dk }}</span>
          <el-tag v-else type="danger" size="small">未找到</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="JZD 界址点" min-width="130" show-overflow-tooltip>
        <template #default="{ row }">{{ row.layers.jzd || "未找到" }}</template>
      </el-table-column>
      <el-table-column label="JZX 界址线" min-width="130" show-overflow-tooltip>
        <template #default="{ row }">{{ row.layers.jzx || "未找到" }}</template>
      </el-table-column>
      <el-table-column label="处理" width="130">
        <template #default="{ row }">
          <el-tag v-if="!row.importable" type="danger" size="small">跳过（缺 DK）</el-tag>
          <el-tag v-else-if="row.missingLayers.length" type="warning" size="small">导入（缺 {{ row.missingLayers.join("/").toUpperCase() }}）</el-tag>
          <el-tag v-else type="success" size="small">导入</el-tag>
        </template>
      </el-table-column>
    </el-table>
    <div v-if="inspectionData?.unmatchedShp?.length" class="inspection-note">
      未配对的矢量文件（本次不导入）：{{ inspectionData.unmatchedShp.join("；") }}
    </div>
    <div v-if="inspectionData?.ignoredShpCount" class="inspection-note">
      另有 {{ inspectionData.ignoredShpCount }} 个非 DK/JZD/JZX 图层文件，按约定忽略。
    </div>
    <div class="inspection-note">多权属库将按上表顺序依次导入，界址点/界址线按地块图形自动生成，JZD/JZX 缺失时仅由图形推导。</div>
    <template #footer>
      <el-button @click="inspectionVisible = false">取消</el-button>
      <el-button :loading="confirming" type="success" @click="handleConfirmInspection">按以上方案导入</el-button>
    </template>
  </el-dialog>

  <el-drawer v-model="rowsVisible" title="导入行明细" size="70%">
    <div class="toolbar">
      <div class="toolbar-actions">
        <el-select v-model="rowStatusFilter" clearable placeholder="行状态" style="width: 150px" @change="reloadRows">
          <el-option label="成功" value="success" />
          <el-option label="失败" value="failed" />
        </el-select>
        <el-button plain @click="reloadRows">刷新</el-button>
        <el-button
          v-if="canManage"
          plain
          type="primary"
          :disabled="!selectedFailedRows.length"
          :loading="batchFixing"
          @click="handleBatchFixImport"
        >批量修正导入{{ selectedFailedRows.length ? `（${selectedFailedRows.length}）` : "" }}</el-button>
      </div>
    </div>
    <el-table v-loading="rowLoading" :data="detailRows" border @selection-change="onRowSelectionChange">
      <el-table-column v-if="canManage" type="selection" width="45" :selectable="(row) => row.status === 'failed'" />
      <el-table-column prop="rowNo" label="行号" width="80" />
      <el-table-column prop="entityType" label="类型" width="110" />
      <el-table-column prop="entityKey" label="业务键" min-width="180" />
      <el-table-column prop="operationType" label="操作" width="100" />
      <el-table-column prop="status" label="状态" width="110">
        <template #default="{ row }">
          <el-tag v-if="row.status === 'success' && row.warningMessage" type="warning">修正导入</el-tag>
          <el-tag v-else :type="row.status === 'success' ? 'success' : 'danger'">{{ row.status === "success" ? "成功" : "失败" }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="errorMessage" label="错误信息" min-width="240" />
      <el-table-column v-if="canManage" label="操作" fixed="right" width="110">
        <template #default="{ row }">
          <el-button v-if="row.status === 'failed'" link type="primary" @click="openFixDialog(row)">修正导入</el-button>
        </template>
      </el-table-column>
    </el-table>
  </el-drawer>

  <el-dialog v-model="fixVisible" title="修正错误数据并重新导入" width="720px">
    <el-alert
      v-if="fixRow"
      class="upload-tip"
      type="warning"
      show-icon
      :closable="false"
      :title="`第 ${fixRow.rowNo} 行（${fixRow.entityType}）原错误：${fixRow.errorMessage || '未知'}`"
    />
    <el-alert class="upload-tip" type="info" show-icon :closable="false" title="修正字段值后重新导入；导入成功后该行会标记为「修正导入」，原错误信息保留在行明细中。" />
    <el-table :data="fixFields" v-loading="fixSubmitting" border max-height="420">
      <el-table-column prop="name" label="字段" width="180" />
      <el-table-column label="值">
        <template #default="{ row }">
          <el-input v-model="row.value" :disabled="fixSubmitting" />
        </template>
      </el-table-column>
    </el-table>
    <template #footer>
      <el-button @click="fixVisible = false">取消</el-button>
      <el-button :loading="fixSubmitting" type="success" @click="handleFixImport">修正并导入</el-button>
    </template>
  </el-dialog>

  <!-- 数据中心特有：清单导入（无批次口径；建库中心清单导入走批次任务页） -->
  <IssuerXlsImportDialog v-model="issuerListImportVisible" />
  <ContractorListImportDialog v-model="contractorListImportVisible" />
</template>

<script setup>
import { computed, onUnmounted, reactive, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";

import {
  createImportBatch,
  cancelImport,
  confirmImportPackage,
  downloadFailedImportRows,
  fetchImportBatches,
  fetchImportProgress,
  fetchImportRows,
  reimportImportRow,
  reimportRowsBatch,
  rollbackImport,
  uploadImportGbPackage,
  uploadImportGdb,
} from "../api/dataImport";
import { fetchRegionChildren, searchRegions } from "../api/region";
import { useAuthStore } from "../stores/auth";
import IssuerXlsImportDialog from "../components/issuers/IssuerXlsImportDialog.vue";
import ContractorListImportDialog from "../components/dataCenter/ContractorListImportDialog.vue";

const authStore = useAuthStore();
const canManage = computed(() => authStore.hasPermission("contractors.manage"));

// ── 数据中心清单导入（无批次口径）──
const issuerListImportVisible = ref(false);
const contractorListImportVisible = ref(false);

const loading = ref(false);
const submitting = ref(false);
const uploading = ref(false);
const rowLoading = ref(false);
const rows = ref([]);
const total = ref(0);
const page = ref(1);
const pageSize = ref(20);
const keyword = ref("");
const createVisible = ref(false);
const uploadVisible = ref(false);
const rowsVisible = ref(false);
const activeBatch = ref(null);
const selectedFile = ref(null);
const uploadKind = ref("gdb");
const importProgress = ref(null);
const detailRows = ref([]);
const rowStatusFilter = ref("");
const regionTree = ref([]);
const regionTreeProps = { label: "fullName", children: "children", isLeaf: "leaf" };
const selectedRegionMap = ref(new Map());
const form = reactive({ importName: "", sourceOrg: "", regionId: undefined, regionCode: "", regionName: "", remark: "" });
const uploadAccept = ".zip,application/zip";
const importDoneStatuses = ["success", "partial_success", "failed", "canceled"];
const importActiveBatchStatuses = ["processing"];

// ── 上传确认交互（区域冲突 / 非标准包发现清单）──
const inspectionVisible = ref(false);
const inspectionData = ref(null);
const inspectionConflict = ref([]);
const inspectionStoredFile = ref("");
const confirming = ref(false);
const inspectionUnitRows = computed(() => {
  const units = inspectionData.value?.units || [];
  return units.map((unit) => ({
    ...unit,
    regionCodesText: (unit.regionCodes || []).join(", ") || "-",
  }));
});

let progressTimer = null;
let regionSearchTimer = null;

const progressBarStatus = computed(() => {
  if (!importProgress.value) return undefined;
  if (importProgress.value.status === "failed" || importProgress.value.status === "canceled") return "exception";
  if (importDoneStatuses.includes(importProgress.value.status)) return "success";
  return undefined;
});

const canCancelImport = computed(() => {
  return importProgress.value && !importDoneStatuses.includes(importProgress.value.status) && importProgress.value.status !== "cancel_requested";
});

function importStatusLabel(value) {
  return { uploaded: "已创建", processing: "处理中", canceled: "已取消", rolled_back: "已回滚", success: "成功", partial_success: "部分成功", failed: "失败" }[value] || value;
}

function progressStatusLabel(value) {
  return {
    queued: "等待导入",
    running: "正在导入",
    processing: "处理中",
    cancel_requested: "正在取消",
    canceled: "已取消",
    rolled_back: "已回滚",
    success: "导入成功",
    partial_success: "部分成功",
    failed: "导入失败",
  }[value] || value;
}

function canRollback(row) {
  return canManage.value && ["success", "partial_success", "failed", "canceled"].includes(row.status);
}

function isActiveImportBatch(row) {
  return row && importActiveBatchStatuses.includes(row.status);
}

async function loadBatches() {
  loading.value = true;
  try {
    const { data } = await fetchImportBatches({ page: page.value, page_size: pageSize.value, keyword: keyword.value || undefined });
    rows.value = data.data.items;
    total.value = data.data.total;
  } finally {
    loading.value = false;
  }
}

function openCreateDialog() {
  Object.assign(form, { importName: "", sourceOrg: "", regionId: undefined, regionCode: "", regionName: "", remark: "" });
  createVisible.value = true;
}

// 判断所选批次区域是否比当前账号的授权范围粗（如授权到镇、批次选到县）。
// 这种情况下允许建批次，但导入时授权范围外的数据行会被逐行拒绝。
function regionCoarserThanScope(regionCode) {
  const user = authStore.user;
  if (!user || user.dataScope === "all") return false;
  const codes = (user.regionPermissions || []).map((item) => item.regionCode).filter(Boolean);
  if (!codes.length || !regionCode) return false;
  return codes.some((code) => code.startsWith(regionCode) && code !== regionCode);
}

async function handleCreate() {
  if (!form.importName.trim()) {
    ElMessage.warning("请输入导入名称");
    return;
  }
  if (!form.regionCode) {
    ElMessage.warning("请选择导入区域");
    return;
  }
  submitting.value = true;
  try {
    await createImportBatch({
      ...form,
      importName: form.importName.trim(),
      sourceType: "gdb",
      regionId: undefined,
    });
    ElMessage.success("导入批次已创建");
    if (regionCoarserThanScope(form.regionCode)) {
      ElMessage({
        type: "warning",
        duration: 8000,
        message: "所选区域大于当前账号的授权范围：批次已允许创建，但导入时只能导入授权范围内的数据，范围外的数据行会导入失败。",
      });
    }
    createVisible.value = false;
    await loadBatches();
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || "保存失败，请稍后重试");
  } finally {
    submitting.value = false;
  }
}

function flattenRegions(nodes, result = []) {
  for (const item of nodes || []) {
    result.push(item);
    flattenRegions(item.children, result);
  }
  return result;
}

function handleRegionChange(value) {
  const selected = selectedRegionMap.value.get(value) || flattenRegions(regionTree.value).find((item) => item.id === value);
  form.regionCode = selected?.code || "";
  form.regionName = selected?.fullName || "";
}

function rememberRegions(nodes) {
  for (const item of nodes || []) {
    selectedRegionMap.value.set(item.id, item);
    rememberRegions(item.children || []);
  }
}

async function loadRegionRoots() {
  const { data } = await fetchRegionChildren({ includeGroups: true });
  regionTree.value = data.data;
  rememberRegions(regionTree.value);
}

async function loadRegionNode(node, resolve) {
  if (node.level === 0) {
    resolve(regionTree.value);
    return;
  }
  const { data } = await fetchRegionChildren({ parentId: node.data.id, includeGroups: true });
  rememberRegions(data.data);
  resolve(data.data);
}

function handleRegionFilter(keyword) {
  window.clearTimeout(regionSearchTimer);
  regionSearchTimer = window.setTimeout(async () => {
    if (!keyword) {
      await loadRegionRoots();
      return;
    }
    const { data } = await searchRegions({ keyword, includeGroups: true, limit: 80 });
    regionTree.value = data.data;
    rememberRegions(regionTree.value);
  }, 250);
}

async function openUploadDialog(row) {
  stopProgressPolling();
  activeBatch.value = row;
  selectedFile.value = null;
  uploadKind.value = "gdb";
  importProgress.value = null;
  uploading.value = false;

  // Always fetch latest progress from backend to check for active uploads
  try {
    const { data } = await fetchImportProgress(row.id);
    const progress = data.data;
    if (progress && ["queued", "running", "processing", "cancel_requested"].includes(progress.status)) {
      importProgress.value = progress;
      uploading.value = true;
      uploadVisible.value = true;
      startProgressPolling();
      ElMessage.warning("该批次正在导入中，请等待完成后再上传新数据");
      return;
    }
    if (progress && importDoneStatuses.includes(progress.status)) {
      row.status = progress.status;
      row.totalCount = progress.totalRows;
      row.successCount = progress.successRows;
      row.failedCount = progress.failedRows;
    }
  } catch {
    // If progress fetch fails, fall through to open dialog normally
  }

  uploadVisible.value = true;
}

function buildProgressFromBatch(row) {
  const totalRows = row.totalCount || 0;
  const processedRows = (row.successCount || 0) + (row.failedCount || 0);
  return {
    batchId: row.id,
    jobId: null,
    status: row.status,
    totalRows,
    processedRows,
    successRows: row.successCount || 0,
    failedRows: row.failedCount || 0,
    percent: totalRows ? Number(((processedRows * 100) / totalRows).toFixed(2)) : 0,
    message: "正在获取导入进度",
  };
}

function handleFileChange(event) {
  selectedFile.value = event.target.files?.[0] || null;
}

async function handleUpload() {
  if (!activeBatch.value || !selectedFile.value) {
    ElMessage.warning(uploadKind.value === "gdb" ? "请先选择 GDB ZIP 文件" : "请先选择国标包 ZIP 文件");
    return;
  }
  const formData = new FormData();
  formData.append("file", selectedFile.value);
  uploading.value = true;
  try {
    const uploader = uploadKind.value === "gdb" ? uploadImportGdb : uploadImportGbPackage;
    const { data } = await uploader(activeBatch.value.id, formData);
    const result = data.data || {};
    // 需要用户确认的场景：后端尚未启动导入，确定才导、取消不导
    if (result.status === "needs_confirmation") {
      uploading.value = false;
      if (result.confirmReason === "region_conflict") {
        await confirmRegionConflictAndImport(result);
      } else {
        inspectionConflict.value = result.warnings || [];
        inspectionData.value = result.inspection;
        inspectionStoredFile.value = result.storedFile || "";
        inspectionVisible.value = true;
      }
      return;
    }
    importProgress.value = {
      batchId: activeBatch.value.id,
      jobId: result.jobId,
      status: result.status,
      totalRows: 0,
      processedRows: 0,
      percent: 0,
      message: "后台导入任务已提交",
    };
    ElMessage.success("导入任务已提交");
    startProgressPolling();
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || "导入失败");
    uploading.value = false;
  }
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

async function confirmRegionConflictAndImport(result) {
  const lines = (result.warnings || []).map((item) => `・ ${escapeHtml(item)}`).join("<br/>");
  try {
    await ElMessageBox.confirm(
      `检测到区域占用冲突：<br/><br/>${lines}<br/><br/>确定继续导入吗？`,
      "区域占用提示",
      {
        type: "warning",
        dangerouslyUseHTMLString: true,
        confirmButtonText: "继续导入",
        cancelButtonText: "取消",
      },
    );
  } catch {
    return; // 用户取消：不导入
  }
  await startConfirmedImport(result.storedFile, uploadKind.value);
}

async function startConfirmedImport(storedFile, kind) {
  if (!activeBatch.value || !storedFile) return;
  uploading.value = true;
  try {
    const { data } = await confirmImportPackage(activeBatch.value.id, storedFile, kind);
    inspectionVisible.value = false;
    inspectionData.value = null;
    inspectionConflict.value = [];
    inspectionStoredFile.value = "";
    importProgress.value = {
      batchId: activeBatch.value.id,
      jobId: data.data?.jobId,
      status: data.data?.status || "queued",
      totalRows: 0,
      processedRows: 0,
      percent: 0,
      message: "后台导入任务已提交",
    };
    ElMessage.success("导入任务已提交");
    startProgressPolling();
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || "确认导入失败");
    uploading.value = false;
  }
}

async function handleConfirmInspection() {
  if (!activeBatch.value || !inspectionStoredFile.value) return;
  confirming.value = true;
  try {
    await startConfirmedImport(inspectionStoredFile.value, "gb_package");
  } finally {
    confirming.value = false;
  }
}

function startProgressPolling() {
  stopProgressPolling();
  pollImportProgress();
  progressTimer = window.setInterval(pollImportProgress, 1500);
}

function stopProgressPolling() {
  if (progressTimer) {
    window.clearInterval(progressTimer);
    progressTimer = null;
  }
}

async function pollImportProgress() {
  if (!activeBatch.value) return;
  try {
    const { data } = await fetchImportProgress(activeBatch.value.id);
    importProgress.value = data.data;
    if (importDoneStatuses.includes(importProgress.value.status)) {
      stopProgressPolling();
      uploading.value = false;
      await loadBatches();
    }
  } catch (error) {
    stopProgressPolling();
    uploading.value = false;
    ElMessage.error(error.response?.data?.detail || "获取导入进度失败");
  }
}

async function handleCancelImport() {
  if (!activeBatch.value) return;
  try {
    const { data } = await cancelImport(activeBatch.value.id);
    importProgress.value = data.data;
    ElMessage.info("已请求取消导入");
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || "取消导入失败");
  } finally {
    await loadBatches();
  }
}

async function handleRollback(row) {
  try {
    await ElMessageBox.confirm(`确认回滚导入批次「${row.importName}」吗？`, "回滚导入", {
      type: "warning",
      confirmButtonText: "回滚",
      cancelButtonText: "取消",
    });
  } catch {
    return;
  }
  try {
    await rollbackImport(row.id);
    ElMessage.success("批次已回滚");
    await loadBatches();
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || "回滚失败");
  }
}

async function handleDownloadFailedRows(row) {
  const { data } = await downloadFailedImportRows(row.id);
  downloadBlob(data, `${row.importNo || row.id}_failed_rows.csv`);
}

function downloadBlob(data, filename) {
  const url = URL.createObjectURL(data);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

async function openRows(row) {
  activeBatch.value = row;
  rowStatusFilter.value = "";
  rowsVisible.value = true;
  await reloadRows();
}

async function reloadRows() {
  if (!activeBatch.value) {
    detailRows.value = [];
    return;
  }
  rowLoading.value = true;
  try {
    const { data } = await fetchImportRows(activeBatch.value.id, {
      page: 1,
      page_size: 200,
      status: rowStatusFilter.value || undefined,
    });
    detailRows.value = data.data.items;
  } finally {
    rowLoading.value = false;
  }
}

const fixVisible = ref(false);
const fixSubmitting = ref(false);
const fixRow = ref(null);
const fixFields = ref([]);

function openFixDialog(row) {
  fixRow.value = row;
  const source = row.normalizedData && Object.keys(row.normalizedData).length ? row.normalizedData : row.rawData || {};
  fixFields.value = Object.entries(source).map(([name, value]) => ({
    name,
    value: value === null || value === undefined ? "" : String(value),
  }));
  fixVisible.value = true;
}

async function handleFixImport() {
  if (!activeBatch.value || !fixRow.value) return;
  const patch = {};
  for (const field of fixFields.value) {
    patch[field.name] = field.value.trim() === "" ? null : field.value;
  }
  try {
    await ElMessageBox.confirm("确认按修正后的数据重新导入该行吗？导入成功后该行将标记为「修正导入」。", "修正导入", {
      type: "warning",
      confirmButtonText: "修正并导入",
      cancelButtonText: "取消",
    });
  } catch {
    return;
  }
  fixSubmitting.value = true;
  try {
    const { data } = await reimportImportRow(activeBatch.value.id, fixRow.value.id, patch);
    if (data.data?.status === "success") {
      ElMessage.success("修正导入成功");
      fixVisible.value = false;
      await reloadRows();
      await loadBatches();
    } else {
      ElMessage.error(data.data?.errorMessage || "修正导入失败");
      await reloadRows();
    }
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || "修正导入失败");
  } finally {
    fixSubmitting.value = false;
  }
}

function handlePageChange(value) {
  page.value = value;
  loadBatches();
}

const selectedFailedRows = ref([]);
const batchFixing = ref(false);

function onRowSelectionChange(rows) {
  selectedFailedRows.value = rows.filter((r) => r.status === "failed");
}

async function handleBatchFixImport() {
  if (!activeBatch.value || !selectedFailedRows.value.length) return;
  const ids = selectedFailedRows.value.map((r) => r.id);
  try {
    await ElMessageBox.confirm(
      `确认按原数据重新导入选中的 ${ids.length} 行失败数据吗？成功后这些行将标记为「修正导入」。`,
      "批量修正导入",
      { type: "warning", confirmButtonText: "批量重试导入", cancelButtonText: "取消" },
    );
  } catch {
    return;
  }
  batchFixing.value = true;
  try {
    const { data } = await reimportRowsBatch(activeBatch.value.id, ids);
    const result = data.data || {};
    if (!result.failed) {
      ElMessage.success(`批量修正导入完成：成功 ${result.success ?? 0} 行`);
    } else {
      const detail = (result.errors || [])
        .map((e) => `行${e.rowNo}：${e.error}`)
        .join("；");
      ElMessage({
        type: "warning",
        duration: 8000,
        message: `批量修正导入完成：成功 ${result.success} 行，失败 ${result.failed} 行${detail ? `。${detail}` : ""}`,
      });
    }
    await reloadRows();
    await loadBatches();
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || "批量修正导入失败");
  } finally {
    batchFixing.value = false;
  }
}

async function loadRegionTree() {
  await loadRegionRoots();
}

loadRegionTree();
loadBatches();
onUnmounted(() => {
  stopProgressPolling();
  window.clearTimeout(regionSearchTimer);
});
</script>

<style scoped>
.upload-tip {
  margin-bottom: 16px;
}

.import-progress {
  margin-top: 12px;
}

.progress-meta {
  display: flex;
  justify-content: space-between;
  margin-bottom: 8px;
  color: var(--el-text-color-regular);
  font-size: 13px;
}

.progress-message {
  min-height: 20px;
  margin-top: 8px;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}

.inspection-note {
  margin-top: 8px;
  color: var(--el-text-color-secondary);
  font-size: 13px;
  line-height: 1.6;
  word-break: break-all;
}
</style>
