<template>
  <section class="panel table-page">
    <div class="toolbar">
      <div class="panel-title">承包地块管理</div>
      <div class="toolbar-actions toolbar-uniform">
        <el-input
          v-model="keyword"
          clearable
          placeholder="搜索发包方/承包方名称或编码"
          style="width: 250px"
          @keyup.enter="handleSearch"
          @clear="handleSearch"
        />
        <el-button plain @click="handleSearch">查询</el-button>
        <el-button plain @click="load">刷新</el-button>
        <el-button v-if="canManage" plain :disabled="!batchId" @click="importVisible = true">导入</el-button>
        <el-button v-if="canManage" type="primary" :disabled="!batchId" @click="handleAdd">添加</el-button>
        <el-button
          v-if="canManage"
          plain
          type="warning"
          :disabled="!orphanSelectedCount || !batchId"
          @click="handleAttachOrphans"
        >
          挂接到承包户{{ orphanSelectedCount ? `(${orphanSelectedCount})` : "" }}
        </el-button>
        <el-button
          v-if="canManage"
          plain
          type="danger"
          :disabled="!manageableSelectedCount || !batchId"
          @click="handleDelete"
        >
          删除{{ manageableSelectedCount ? `(${manageableSelectedCount})` : "" }}
        </el-button>
        <el-button
          v-if="canManage"
          plain
          type="primary"
          :disabled="!manageableSelectedCount || !batchId"
          @click="initializeVisible = true"
        >
          数据初始化{{ manageableSelectedCount ? `(${manageableSelectedCount})` : "" }}
        </el-button>
        <el-button
          v-if="canManage"
          plain
          type="success"
          :disabled="!batchId"
          @click="handleBatchSplit"
        >
          批量创建地块
        </el-button>
        <el-dropdown
          trigger="click"
          :disabled="!manageableSelectedCount || exporting"
          @command="handleExportCommand"
        >
          <el-button
            plain
            :disabled="!manageableSelectedCount || exporting"
            :loading="exporting"
          >
            导出{{ manageableSelectedCount ? `(${manageableSelectedCount})` : "" }}
          </el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="survey">地块调查表</el-dropdown-item>
              <el-dropdown-item command="sketch">地块示意图</el-dropdown-item>
              <el-dropdown-item command="vector">矢量数据</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </div>

    <div class="parcel-workspace" :class="{ 'is-batch-collapsed': batchPanelCollapsed }">
      <SurveyBatchPanel v-model="activeBatch" v-model:collapsed="batchPanelCollapsed" />

      <div class="parcel-main">
        <div class="table-shell">
          <div class="table-scroll">
        <el-table
          v-loading="loading"
          ref="parcelTable"
          :data="treeRows"
          row-key="rowKey"
          :tree-props="{ children: 'children' }"
          default-expand-all
          border
          :row-class-name="rowClassName"
          @selection-change="handleSelectionChange"
          @select="handleSelect"
          @select-all="handleSelectAll"
          @row-click="handleRowClick"
          @row-dblclick="handleRowDblClick"
        >
          <el-table-column type="selection" width="44" :selectable="isSelectableRow" />
          <el-table-column label="地块名称" min-width="240">
            <template #default="{ row }">
              <span :class="{ 'parcel-group-label': row.isGroup }">{{ row.dkmc || "-" }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="dkbm" label="地块编码" min-width="190" show-overflow-tooltip />
          <el-table-column prop="imageNumber" label="图幅编号" min-width="170" show-overflow-tooltip />
          <el-table-column label="二轮合同面积(亩)" min-width="140" align="right">
            <template #default="{ row }">{{ formatAreaValue(row.twoRoundArea) }}</template>
          </el-table-column>
          <el-table-column label="实测面积(亩)" min-width="120" align="right">
            <template #default="{ row }">{{ formatAreaValue(row.actualArea) }}</template>
          </el-table-column>
          <el-table-column label="延包面积(亩)" min-width="120" align="right">
            <template #default="{ row }">{{ formatAreaValue(row.delayArea) }}</template>
          </el-table-column>
          <el-table-column label="确权面积(亩)" min-width="120" align="right">
            <template #default="{ row }">{{ formatAreaValue(row.confirmedArea) }}</template>
          </el-table-column>
          <el-table-column prop="landUseLabel" label="土地利用类型" min-width="120" />
          <el-table-column prop="parcelCategoryLabel" label="地块类别" min-width="110" />
          <el-table-column prop="basicFarmlandLabel" label="基本农田" min-width="90" align="center" />
          <el-table-column prop="stockParcelLabel" label="是否确股地块" min-width="110" align="center" />
          <el-table-column prop="remark" label="备注" min-width="140" show-overflow-tooltip />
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
      </div>
    </div>

    <AddParcelDialog
      ref="addParcelDialog"
      :batch-id="batchId"
      :contractor-uid="addTarget?.contractorUid || ''"
      :existing-parcel-codes="addExistingCodes"
      :require-geometry="false"
      @done="handleAddDone"
    />

    <ContractorResultDialog
      ref="contractorDialog"
      v-model="contractorDialogVisible"
      :active-batch="selectedBatch"
      :can-manage="canManage"
      :can-write="true"
      :tasks="[]"
      :active-region-code="selectedBatch?.regionCode || ''"
      :active-region-label="selectedBatch?.regionName || ''"
      @saved="load"
    />

    <ParcelImportDialog
      v-model="importVisible"
      :batch="selectedBatch"
      @imported="load"
    />

    <AttachOrphanDialog
      ref="attachOrphanDialog"
      :batch-id="batchId"
      @done="load"
    />

    <!-- 批量创建地块：上传/绘制大地块 + 农户分配 Excel，按方向分割并逐户挂接 -->
    <BatchSplitParcelsDialog ref="batchSplitDialogRef" :batch-id="batchId" :can-manage="canManage" @done="load" />

    <ParcelInitializeDialog
      v-model="initializeVisible"
      :rows="manageableSelectedRows"
      @initialized="load"
    />

    <ParcelVectorExportDialog
      v-model="vectorVisible"
      :rows="manageableSelectedRows"
    />

    <!-- 批量导出进度条：逐个目标请求后前端打包，真实反映每户/每地块完成情况。 -->
    <el-dialog
      v-model="exportDialogVisible"
      title="批量导出"
      width="440px"
      :close-on-click-modal="false"
      :close-on-press-escape="false"
      :show-close="false"
    >
      <el-progress :percentage="exportProgress" :stroke-width="14" />
      <div class="export-progress-text">{{ exportProgressText }}</div>
      <template #footer>
        <el-button @click="cancelBatchExport">取消导出</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<script setup>
import { computed, nextTick, onMounted, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { zipSync } from "fflate";

import AddParcelDialog from "../components/survey/AddParcelDialog.vue";
import AttachOrphanDialog from "../components/survey/AttachOrphanDialog.vue";
import BatchSplitParcelsDialog from "../components/survey/BatchSplitParcelsDialog.vue";
import ParcelImportDialog from "../components/survey/ParcelImportDialog.vue";
import ParcelInitializeDialog from "../components/survey/ParcelInitializeDialog.vue";
import ParcelVectorExportDialog from "../components/survey/ParcelVectorExportDialog.vue";
import ContractorResultDialog from "../components/survey/view/ContractorResultDialog.vue";
import SurveyBatchPanel from "../components/survey/SurveyBatchPanel.vue";
import {
  exportParcelSketchPdf,
  exportParcelSurveyDocx,
  fetchCurrentSurveyBatch,
  fetchOrphanParcels,
  fetchParcelsOverview,
  fetchSurveyBatches,
  persistSurveyPendingOperation,
  removeSurveyParcel,
} from "../api/survey";
import { useDictionary } from "../composables/useDictionary";
import { useAuthStore } from "../stores/auth";
import { sqmToMu } from "../utils/areaUnits";

const { labelOf: landUseLabel } = useDictionary("nyt2539_c09_land_use");
const { labelOf: parcelCategoryLabel } = useDictionary("nyt2539_c07_parcel_category");
const { labelOf: yesNoLabel } = useDictionary("nyt2539_c19_yes_no");

const authStore = useAuthStore();
const canManage = computed(() => authStore.hasPermission("contractors.manage"));

const loading = ref(false);
const exporting = ref(false);
const items = ref([]);
// 未挂接到任何承包户的地块（兜底分组）：以地块表为起点另查，不占承包方分页。
const orphanItems = ref([]);
const total = ref(0);
const page = ref(1);
const pageSize = ref(20);
const keyword = ref("");
const selectedRows = ref([]);
const currentRow = ref(null);
// 点击选中的地块编码：列表里用加重颜色标出，便于和弹窗内的地块、地图图形对应。
const highlightedDkbm = ref("");

// 左侧调查批次面板：选中批次后列表只显示该批次范围内承包户的地块。
const activeBatch = ref(null);
const batchPanelCollapsed = ref(false);
const batchId = computed(() => activeBatch.value?.id ?? null);
const importVisible = ref(false);
const initializeVisible = ref(false);
const vectorVisible = ref(false);
const selectedBatch = computed(() => activeBatch.value);

const addParcelDialog = ref(null);
const addTarget = ref(null);
const addExistingCodes = ref([]);
const contractorDialog = ref(null);
const contractorDialogVisible = ref(false);

// 表格实例：农户行勾选级联子地块时需要调 toggleRowSelection。
const parcelTable = ref(null);

function toNumber(value) {
  if (value === null || value === undefined || value === "") return null;
  const num = Number(value);
  return Number.isFinite(num) ? num : null;
}

/** 二轮合同面积（亩）：优先 NY/T 原合同面积（亩），否则由平方米换算。 */
function twoRoundAreaMu(parcel) {
  const mu = toNumber(parcel.yhtmjm);
  if (mu !== null) return mu;
  const sqm = toNumber(parcel.htmj);
  return sqm !== null ? sqmToMu(sqm) : 0;
}

/** 实测面积（亩）：库内为平方米。 */
function actualAreaMu(parcel) {
  const sqm = toNumber(parcel.scmj);
  return sqm !== null ? sqmToMu(sqm) : 0;
}

/** 确权面积（亩）：优先 NY/T 确权（合同）面积（亩），否则退回实测面积。 */
function confirmedAreaMu(parcel) {
  const mu = toNumber(parcel.htmjm);
  if (mu !== null) return mu;
  return actualAreaMu(parcel);
}

/** 延包面积：CS 版对应 ZD_CBD.YBMJ，当前 Web 结果表尚未落该字段，固定 0.00。 */
function delayAreaMu() {
  return 0;
}

function formatAreaValue(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) return "";
  return num.toFixed(2);
}

function sumBy(rows, key) {
  return rows.reduce((acc, row) => acc + (Number(row[key]) || 0), 0);
}

function toParcelRow(parcel, group) {
  return {
    rowKey: `parcel-${parcel.cbfbm}-${parcel.dkbm}`,
    isGroup: false,
    cbfbm: parcel.cbfbm,
    cbfmc: group?.cbfmc || parcel.cbfmc || "",
    contractorUid: group?.contractorUid || "",
    taskStatus: group?.taskStatus,
    investigatedAt: group?.investigatedAt,
    dkmc: parcel.dkmc,
    dkbm: parcel.dkbm,
    imageNumber: parcel.image_number || "",
    twoRoundArea: twoRoundAreaMu(parcel),
    actualArea: actualAreaMu(parcel),
    delayArea: delayAreaMu(parcel),
    confirmedArea: confirmedAreaMu(parcel),
    landUseLabel: landUseLabel(parcel.tdlylx) || parcel.tdlylx || "",
    parcelCategoryLabel: parcelCategoryLabel(parcel.dklb) || parcel.dklb || "",
    basicFarmlandLabel: yesNoLabel(parcel.sfjbnt) || (parcel.sfjbnt === "1" ? "是" : "否"),
    stockParcelLabel: yesNoLabel(parcel.sfqqqg) || (parcel.sfqqqg === "1" ? "是" : "否"),
    remark: parcel.dkbzxx || "",
  };
}

function buildGroup(group) {
  const parcels = (group.parcels || []).map((parcel) => toParcelRow(parcel, group));
  const name = group.cbfmc || group.cbfbm || "";
  return {
    rowKey: `group-${group.cbfbm}`,
    isGroup: true,
    cbfbm: group.cbfbm,
    cbfmc: group.cbfmc,
    contractorUid: group.contractorUid,
    taskStatus: group.taskStatus,
    investigatedAt: group.investigatedAt,
    assignedToName: group.assignedToName,
    dkmc: `${name}(地块数:${group.parcelCount ?? parcels.length})(户号:${group.householdNo})`,
    dkbm: "",
    twoRoundArea: sumBy(parcels, "twoRoundArea"),
    actualArea: sumBy(parcels, "actualArea"),
    delayArea: sumBy(parcels, "delayArea"),
    confirmedArea: sumBy(parcels, "confirmedArea"),
    landUseLabel: "",
    parcelCategoryLabel: "",
    basicFarmlandLabel: "",
    stockParcelLabel: "",
    remark: "",
    children: parcels,
  };
}

const treeRows = computed(() => {
  const rows = items.value.map(buildGroup);
  // 兜底分组：孤儿地块（无任何现势归属关系）以独立分组挂在列表末尾，
  // 保证"没挂到承包户上的地块"也能看见并可挂接恢复。
  const orphanGroup = buildOrphanGroup();
  if (orphanGroup) rows.push(orphanGroup);
  return rows;
});

/** 孤儿地块行：无承包户归属，仅用于展示与「挂接到承包户」入口。 */
function toOrphanRow(parcel) {
  const actual = actualAreaMu({ scmj: parcel.scmj });
  return {
    rowKey: `orphan-${parcel.dkbm}`,
    isGroup: false,
    isOrphan: true,
    cbfbm: "",
    cbfmc: "",
    contractorUid: "",
    dkmc: parcel.dkmc,
    dkbm: parcel.dkbm,
    imageNumber: parcel.imageNumber || "",
    twoRoundArea: 0,
    actualArea: actual,
    delayArea: 0,
    confirmedArea: actual,
    landUseLabel: landUseLabel(parcel.tdlylx) || parcel.tdlylx || "",
    parcelCategoryLabel: parcelCategoryLabel(parcel.dklb) || parcel.dklb || "",
    basicFarmlandLabel: yesNoLabel(parcel.sfjbnt) || (parcel.sfjbnt === "1" ? "是" : "否"),
    stockParcelLabel: "",
    remark: parcel.dkbzxx || "",
  };
}

function buildOrphanGroup() {
  const parcels = orphanItems.value.map(toOrphanRow);
  if (!parcels.length) return null;
  return {
    rowKey: "group-orphan",
    isGroup: true,
    isOrphan: true,
    cbfbm: "",
    cbfmc: "",
    contractorUid: "",
    dkmc: `未挂接地块(地块数:${parcels.length})`,
    dkbm: "",
    twoRoundArea: sumBy(parcels, "twoRoundArea"),
    actualArea: sumBy(parcels, "actualArea"),
    delayArea: sumBy(parcels, "delayArea"),
    confirmedArea: sumBy(parcels, "confirmedArea"),
    landUseLabel: "",
    parcelCategoryLabel: "",
    basicFarmlandLabel: "",
    stockParcelLabel: "",
    remark: "",
    children: parcels,
  };
}

// 已勾选的地块编码：勾选状态下同样用加重颜色显示。
const selectedDkbmSet = computed(() => new Set(
  selectedRows.value.filter((row) => !row.isGroup && row.dkbm).map((row) => row.dkbm),
));

// 勾选分流：孤儿地块只能「挂接到承包户」；删除/初始化/导出等常规批量操作
// 都以非孤儿行为准，避免拿没有承包户归属的行去调按户接口。
const orphanSelectedRows = computed(() => selectedRows.value.filter((row) => row.isOrphan && row.dkbm));
const orphanSelectedCount = computed(() => orphanSelectedRows.value.length);
const manageableSelectedRows = computed(() =>
  // 批量操作（删除/初始化/导出）只认具体地块行；农户行勾选仅用于级联勾选其下地块。
  selectedRows.value.filter((row) => !row.isOrphan && !row.isGroup)
);
const manageableSelectedCount = computed(() => manageableSelectedRows.value.length);

function isSelectableRow(row) {
  // 农户（分组）行也可勾选：勾选即级联全选该户下所有地块；空分组不给勾。
  if (row.isGroup) return (row.children || []).length > 0;
  return true;
}

// 承包方汇总行用浅蓝底，普通地块行白底，点击或勾选的地块用加重颜色。
function rowClassName({ row }) {
  if (row?.isGroup) return "parcel-group-row";
  if (row?.dkbm && (row.dkbm === highlightedDkbm.value || selectedDkbmSet.value.has(row.dkbm))) {
    return "parcel-child-row parcel-row-active";
  }
  return "parcel-child-row";
}

// 级联过程中的防重入标记：toggleRowSelection 会再次触发 selection-change。
let selectionSyncing = false;

function handleSelectionChange(rows) {
  selectedRows.value = rows || [];
  if (selectionSyncing) return;
  // 子地块勾选联动农户行：该户地块全部勾上时自动勾选农户行，反之取消。
  selectionSyncing = true;
  nextTick(() => {
    try {
      const selectedSet = new Set(selectedRows.value);
      for (const group of treeRows.value) {
        if (!group.isGroup || !(group.children || []).length) continue;
        const allSelected = group.children.every((child) => selectedSet.has(child));
        const groupSelected = selectedSet.has(group);
        if (allSelected !== groupSelected) {
          parcelTable.value?.toggleRowSelection(group, allSelected);
        }
      }
    } finally {
      selectionSyncing = false;
    }
  });
}

/** 用户点农户行 checkbox：勾选/取消级联到该户下所有地块。 */
function handleSelect(selection, row) {
  if (!row.isGroup || !(row.children || []).length) return;
  const checked = selection.some((item) => item === row);
  selectionSyncing = true;
  try {
    for (const child of row.children) {
      if (!child.isGroup && child.dkbm) {
        parcelTable.value?.toggleRowSelection(child, checked);
      }
    }
  } finally {
    selectionSyncing = false;
  }
}

/** 表头全选：农户行状态级联到其下地块（无论 el-table 是否已包含子行）。 */
function handleSelectAll(selection) {
  const selectedSet = new Set(selection || []);
  selectionSyncing = true;
  try {
    for (const group of treeRows.value) {
      if (!group.isGroup || !(group.children || []).length) continue;
      const checked = selectedSet.has(group);
      for (const child of group.children) {
        if (!child.isGroup && child.dkbm) {
          parcelTable.value?.toggleRowSelection(child, checked);
        }
      }
    }
  } finally {
    selectionSyncing = false;
  }
}

function handleRowClick(row) {
  currentRow.value = row;
  // 点击地块记录即切换到该地块的加重颜色显示；点承包方汇总行则清除选中强调。
  if (!row?.isGroup && row?.dkbm) {
    highlightedDkbm.value = row.dkbm;
  } else {
    highlightedDkbm.value = "";
  }
}

function resolveTargetGroup() {
  const row = currentRow.value || selectedRows.value[0];
  if (!row?.cbfbm) return null;
  return items.value.find((group) => group.cbfbm === row.cbfbm) || null;
}

async function handleAdd() {
  if (!batchId.value) {
    ElMessage.warning("请先选择调查批次");
    return;
  }
  const group = resolveTargetGroup();
  if (!group) {
    ElMessage.warning("请先点击选择承包方或地块，再新增地块");
    return;
  }
  addTarget.value = group;
  addExistingCodes.value = (group.parcels || []).map((parcel) => parcel.dkbm).filter(Boolean);
  await nextTick();
  addParcelDialog.value?.open();
}

async function handleAddDone(operation) {
  if (!batchId.value || !addTarget.value) return;
  try {
    await persistSurveyPendingOperation(batchId.value, addTarget.value.contractorUid, operation);
    ElMessage.success("承包地块已添加");
    await load();
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || "添加承包地块失败");
  }
}

async function handleDelete() {
  if (!batchId.value) {
    ElMessage.warning("请先选择调查批次");
    return;
  }
  const rows = selectedRows.value.filter((row) => !row.isGroup && row.dkbm && !row.isOrphan);
  if (!rows.length) {
    ElMessage.warning(
      orphanSelectedCount.value
        ? "未挂接地块请使用「挂接到承包户」恢复归属"
        : "请先勾选要删除的承包地块"
    );
    return;
  }
  let reason = "";
  try {
    const { value } = await ElMessageBox.prompt("请输入删除原因", "删除承包地块", {
      confirmButtonText: "删除",
      cancelButtonText: "取消",
      inputType: "textarea",
      type: "warning",
      inputValidator: (text) => Boolean(text?.trim()) || "请输入删除原因",
    });
    reason = value;
  } catch {
    return;
  }

  const groups = new Map();
  for (const row of rows) {
    const list = groups.get(row.contractorUid) || [];
    list.push(row.dkbm);
    groups.set(row.contractorUid, list);
  }

  let failed = 0;
  for (const [contractorUid, dkbms] of groups) {
    for (const dkbm of dkbms) {
      try {
        await removeSurveyParcel(batchId.value, contractorUid, { dkbm, reason });
      } catch {
        failed += 1;
      }
    }
  }
  if (failed) {
    ElMessage.warning(`已删除 ${rows.length - failed} 个地块，${failed} 个失败`);
  } else {
    ElMessage.success(`已删除 ${rows.length} 个承包地块`);
  }
  await load();
}

function handleRowDblClick(row) {
  if (row.isGroup) return;
  if (row.isOrphan) {
    ElMessage.warning("该地块未挂接承包户，请先勾选后使用「挂接到承包户」");
    return;
  }
  if (!batchId.value || !selectedBatch.value) {
    ElMessage.warning("请先选择调查批次");
    return;
  }
  if (!row.contractorUid) {
    ElMessage.warning("缺少承包方标识，无法进入编辑");
    return;
  }
  highlightedDkbm.value = row.dkbm || "";
  contractorDialog.value?.openForResult(
    selectedBatch.value,
    {
      batchId: selectedBatch.value.id,
      contractorUid: row.contractorUid,
      cbfbm: row.cbfbm,
      cbfmc: row.cbfmc,
      taskStatus: row.taskStatus,
      investigatedAt: row.investigatedAt,
    },
    { panel: "parcels", dkbm: row.dkbm || "" }
  );
}

function parseFilename(disposition, fallback) {
  if (!disposition) return fallback;
  const utf8 = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
  if (utf8) return decodeURIComponent(utf8[1]);
  const plain = /filename="?([^";]+)"?/i.exec(disposition);
  return plain ? decodeURIComponent(plain[1]) : fallback;
}

function downloadBlob(data, filename) {
  const url = URL.createObjectURL(data);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

// ===== 批量导出（地块调查表 / 地块示意图）：逐个目标请求 + 进度条 =====

const exportDialogVisible = ref(false);
const exportProgress = ref(0);
const exportProgressText = ref("");
let exportCancelRequested = false;

function cancelBatchExport() {
  exportCancelRequested = true;
}

/** zip 内文件名去重：重名时追加 (2)、(3)…序号。 */
function uniqueZipName(name, used) {
  if (!used.has(name)) {
    used.add(name);
    return name;
  }
  const dot = name.lastIndexOf(".");
  const stem = dot > 0 ? name.slice(0, dot) : name;
  const ext = dot > 0 ? name.slice(dot) : "";
  let index = 2;
  while (used.has(`${stem}(${index})${ext}`)) index += 1;
  const finalName = `${stem}(${index})${ext}`;
  used.add(finalName);
  return finalName;
}

/**
 * 批量导出主流程。targets 为导出目标的数组：
 * - 调查表：每地块一个目标（后端语义 = 每地块一个 docx）；
 * - 示意图：每承包户一个目标（后端语义 = 同户地块合并为一个 PDF）。
 * 单个目标走原单请求直接下载；多个目标逐个请求、刷新进度条，最后前端打包 zip。
 */
async function runBatchExport(targets, kind) {
  const isSurvey = kind === "survey";
  if (targets.length === 1) {
    exporting.value = true;
    try {
      const response = isSurvey
        ? await exportParcelSurveyDocx({ items: targets[0] })
        : await exportParcelSketchPdf({ items: targets[0] });
      const isZip = String(response.data?.type || "").includes("zip");
      const fallback = isZip
        ? `承包地块${isSurvey ? "调查表" : "示意图"}.zip`
        : `承包地块${isSurvey ? "调查表" : "示意图"}.${isSurvey ? "docx" : "pdf"}`;
      const filename = parseFilename(response.headers?.["content-disposition"], fallback);
      downloadBlob(response.data, filename);
      ElMessage.success(`已导出 ${targets[0].length} 个地块${isSurvey ? "调查表" : "示意图"}`);
    } catch (error) {
      ElMessage.error(error.response?.data?.detail || "导出失败");
    } finally {
      exporting.value = false;
    }
    return;
  }

  exporting.value = true;
  exportCancelRequested = false;
  exportProgress.value = 0;
  exportProgressText.value = "准备导出…";
  exportDialogVisible.value = true;
  const collected = [];
  const usedNames = new Set();
  const total = targets.length;
  let done = 0;
  let failed = 0;
  try {
    for (const target of targets) {
      if (exportCancelRequested) break;
      const label = isSurvey
        ? target[0]?.dkbm || ""
        : target[0]?.cbfmc || target[0]?.cbfbm || "";
      exportProgressText.value = `正在导出 ${label}（${done + 1}/${total}）`;
      try {
        const response = isSurvey
          ? await exportParcelSurveyDocx({ items: target })
          : await exportParcelSketchPdf({ items: target });
        const fallback = isSurvey
          ? `${target[0]?.dkbm || "地块"}.docx`
          : `${target[0]?.cbfbm || "承包方"}承包地块示意图.pdf`;
        const name = parseFilename(response.headers?.["content-disposition"], fallback);
        // response.data 是 Blob：必须先 arrayBuffer() 再转 Uint8Array，
        // 直接 new Uint8Array(blob) 得到的是长度 0 的空数组（zip 内文件全为 0 字节）。
        const bytes = new Uint8Array(await response.data.arrayBuffer());
        collected.push({
          name: uniqueZipName(name, usedNames),
          bytes,
          type: response.data?.type || "",
        });
      } catch {
        failed += 1;
      }
      done += 1;
      exportProgress.value = Math.round((done / total) * 100);
    }

    if (collected.length === 1) {
      downloadBlob(new Blob([collected[0].bytes], { type: collected[0].type }), collected[0].name);
    } else if (collected.length > 1) {
      const zipped = zipSync(
        Object.fromEntries(collected.map((file) => [file.name, file.bytes])),
        { level: 6 }
      );
      downloadBlob(
        new Blob([zipped], { type: "application/zip" }),
        `承包地块${isSurvey ? "调查表" : "示意图"}.zip`
      );
    }

    if (exportCancelRequested) {
      if (collected.length) {
        ElMessage.warning(`已取消导出：成功 ${collected.length}/${total}，已下载已生成的文件`);
      } else {
        ElMessage.info("已取消导出");
      }
    } else if (failed === total) {
      ElMessage.error("导出失败，请稍后重试");
    } else if (failed) {
      ElMessage.warning(`已导出 ${total - failed}/${total} 个，${failed} 个失败`);
    } else {
      ElMessage.success(`已导出 ${total} 个${isSurvey ? "地块调查表" : "承包地块示意图"}`);
    }
  } finally {
    exportDialogVisible.value = false;
    exporting.value = false;
  }
}

async function handleExportCommand(command) {
  const rows = selectedRows.value.filter((row) => !row.isGroup && row.dkbm && !row.isOrphan);
  if (!rows.length) {
    ElMessage.warning("请先勾选承包地块");
    return;
  }
  if (command === "vector") {
    vectorVisible.value = true;
    return;
  }
  if (command === "sketch") {
    // 示意图按承包户分组导出（与后端"同户合并一个 PDF"语义一致）。
    const groups = new Map();
    for (const row of rows) {
      const key = row.cbfbm || "";
      const list = groups.get(key) || [];
      list.push({ cbfbm: row.cbfbm, dkbm: row.dkbm, cbfmc: row.cbfmc });
      groups.set(key, list);
    }
    await runBatchExport([...groups.values()], "sketch");
    return;
  }
  // 每个目标都是 item 数组：调查表 = 单地块数组；示意图 = 同户地块数组。
  await runBatchExport(
    rows.map((row) => [{ cbfbm: row.cbfbm, dkbm: row.dkbm }]),
    "survey"
  );
}

/** 刷新后按快照 rowKey 还原勾选：地块行直接勾回；农户行在其下地块全部勾回时级联勾上。
 *  刷新后已不存在的行（如被删除）自然还原不上；翻页/搜索/切批次时旧行不在新数据里，等同清空。 */
async function restoreSelection(prevKeys) {
  if (!prevKeys.size) return;
  await nextTick();
  const table = parcelTable.value;
  if (!table) return;
  selectionSyncing = true;
  try {
    table.clearSelection();
    for (const group of treeRows.value) {
      if (!group.isGroup) continue;
      const children = group.children || [];
      for (const child of children) {
        if (prevKeys.has(child.rowKey)) {
          table.toggleRowSelection(child, true);
        }
      }
      if (
        children.length &&
        prevKeys.has(group.rowKey) &&
        children.every((child) => prevKeys.has(child.rowKey))
      ) {
        table.toggleRowSelection(group, true);
      }
    }
  } finally {
    selectionSyncing = false;
  }
}

async function load() {
  // 刷新前快照选中行：数据初始化/导入/添加等操作后列表会重载，重载后按 rowKey 还原勾选。
  const prevSelectedKeys = new Set(selectedRows.value.map((row) => row.rowKey));
  loading.value = true;
  try {
    const { data } = await fetchParcelsOverview({
      page: page.value,
      pageSize: pageSize.value,
      keyword: keyword.value.trim() || undefined,
      batchId: batchId.value || undefined,
    });
    items.value = data.data.items || [];
    total.value = data.data.total || 0;
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || "加载承包地块失败");
  } finally {
    loading.value = false;
  }
  // 孤儿地块独立加载：失败不阻断主清单，仅在控制台可见（兜底分组直接缺席）。
  try {
    const { data } = await fetchOrphanParcels({
      page: 1,
      pageSize: 200,
      keyword: keyword.value.trim() || undefined,
    });
    orphanItems.value = data.data.items || [];
  } catch {
    orphanItems.value = [];
  }
  // 数据就绪后还原刷新前的勾选状态。
  await restoreSelection(prevSelectedKeys);
}

const attachOrphanDialog = ref(null);

const batchSplitDialogRef = ref(null);

function handleBatchSplit() {
  if (!batchId.value) {
    ElMessage.warning("请先选择调查批次");
    return;
  }
  batchSplitDialogRef.value?.open();
}

function handleAttachOrphans() {
  if (!batchId.value) {
    ElMessage.warning("请先选择调查批次");
    return;
  }
  if (!orphanSelectedRows.value.length) {
    ElMessage.warning("请先勾选「未挂接地块」分组下的地块");
    return;
  }
  attachOrphanDialog.value?.open(orphanSelectedRows.value);
}

function handleSearch() {
  page.value = 1;
  load();
}

function handlePageChange(value) {
  page.value = value;
  load();
}

// 批次切换：重置页码并按新批次刷新（取消选中回到全量）。
watch(activeBatch, () => {
  page.value = 1;
  load();
});

// 进入页面默认带出一个批次（与承包方管理同口径）：优先「进入任务」记住的
// 进行中批次，其次最新进行中批次，再次最新批次。否则列表是整库数据、左侧
// 没有选中批次，双击地块会提示“请先选择调查批次”。
onMounted(async () => {
  try {
    const { data } = await fetchCurrentSurveyBatch();
    const remembered = data.data;
    if (remembered?.id && remembered.status === "active") {
      activeBatch.value = remembered;
      return; // watch(activeBatch) 会带着 batchId 触发首次加载
    }
  } catch {
    // 没有记忆批次就走下面的兜底
  }
  try {
    const { data } = await fetchSurveyBatches({ page: 1, page_size: 1, status: "active" });
    const active = data.data?.items?.[0];
    if (active?.id) {
      activeBatch.value = active;
      return;
    }
  } catch {
    // 继续兜底
  }
  try {
    const { data } = await fetchSurveyBatches({ page: 1, page_size: 1 });
    const latest = data.data?.items?.[0];
    if (latest?.id) {
      activeBatch.value = latest;
      return;
    }
  } catch {
    // 没有批次信息时按全量加载
  }
  load();
});
</script>

<style scoped>
/* 左侧调查批次面板 + 地块树表的双栏布局。 */
.parcel-workspace {
  min-width: 0;
  min-height: 0;
  flex: 1 1 auto;
  display: grid;
  grid-template-columns: 280px minmax(0, 1fr);
  gap: 12px;
  overflow: hidden;
}

.parcel-workspace.is-batch-collapsed {
  grid-template-columns: 42px minmax(0, 1fr);
}

.parcel-main {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

@media (max-width: 960px) {
  .parcel-workspace {
    grid-template-columns: 1fr;
    overflow: visible;
  }
}

/* el-table 的 <tr> 由 el-table 内部渲染，不带本组件的 scoped 标记；
   必须从带标记的 .table-shell 用 :deep 下钻，否则行样式不生效。 */
.table-shell :deep(.parcel-group-row > td) {
  background: #dfe9f5 !important;
  font-weight: 600;
}

.parcel-group-label {
  font-weight: 600;
}

.table-shell :deep(.parcel-child-row > td) {
  background: #fff;
}

/* 点击选中的地块：只改底色和文字颜色，不改变行高。 */
.table-shell :deep(.parcel-row-active > td) {
  background: #ffd591 !important;
  color: #8a3b00;
}

/* 批量导出进度弹窗里的当前目标文案。 */
.export-progress-text {
  margin-top: 10px;
  font-size: 13px;
  color: #606266;
  word-break: break-all;
}
</style>
