<template>
  <section class="panel table-page survey-contractor-page">
    <!-- 批次面板必须常驻：activeBatch 为空时它是唯一的批次选择入口，
         放进 v-else 会导致"取消选中 → 面板被卸载 → 死锁空白页"。 -->
    <div class="survey-contractor-body" :class="{ 'is-batch-collapsed': batchPanelCollapsed }">
      <SurveyBatchPanel ref="batchPanelRef" v-model="activeBatch" v-model:collapsed="batchPanelCollapsed" />

      <div v-if="!activeBatch" class="survey-contractor-empty">
        <el-empty description="请先在左侧选择一个调查批次" />
      </div>

      <div v-else class="survey-contractor-main">
        <div class="toolbar">
          <div class="panel-title">承包方管理</div>
          <div class="toolbar-actions toolbar-uniform">
            <el-input v-model="taskKeyword" :disabled="!activeBatch" clearable placeholder="搜索发包方/承包方名称或编码" style="width: 280px" @keyup.enter="handleTaskSearch" />
            <el-button :disabled="!activeBatch" :icon="Search" plain @click="handleTaskSearch">查询</el-button>
            <!-- 「只看未调查」开关：服务端按 task_status=not_started 过滤。 -->
            <el-checkbox
              v-model="onlyUnsurveyed"
              class="unsurveyed-filter"
              :disabled="!activeBatch"
              @change="handleUnsurveyedToggle"
            >
              只看未调查
            </el-checkbox>
            <el-button v-if="canManage" :disabled="!activeBatch || activeBatch?.status === 'finished'" type="primary" @click="openCreateContractor">新增</el-button>
            <el-button v-if="canManage" :disabled="!activeBatch || activeBatch?.status === 'finished' || !selectedTasks.length" plain @click="batchMaintainVisible = true">批量维护</el-button>
            <!-- 不勾选行也可点：弹窗里可切「整个批次」整批换人 -->
            <el-button v-if="canManage" :disabled="!activeBatch || activeBatch?.status === 'finished'" type="success" plain @click="openAssign">分配调查员</el-button>
            <el-button :disabled="!activeBatch" plain @click="exportDialogVisible = true">导出</el-button>
            <el-button v-if="canManage" :disabled="!activeBatch || !selectedTasks.length" plain @click="lockDialogVisible = true">锁定/解锁</el-button>
            <el-button v-if="canManage" :disabled="!activeBatch || activeBatch?.status === 'finished'" plain @click="xlsImportVisible = true">承包户清单导入</el-button>
            <el-button v-if="canManage" :disabled="!activeBatch" plain @click="relationDialogVisible = true">家庭关系处理</el-button>
          </div>
        </div>

        <el-table
          ref="taskTableRef"
          v-loading="taskLoading"
          :data="tasks"
          border
          stripe
          size="small"
          class="survey-table"
          @selection-change="handleSelectionChange"
        >
        <el-table-column type="selection" width="40" fixed="left" />
        <el-table-column prop="cbfbm" label="泗洪承包方编码" width="160" show-overflow-tooltip />
        <el-table-column prop="cbfmc" label="承包方姓名" min-width="120" show-overflow-tooltip>
          <template #default="{ row }">
            <span>{{ row.cbfmc }}</span>
            <el-tag v-if="row.isLocked" class="lock-tag" type="info" size="small" effect="plain">已锁定</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="cbfdz" label="承包方地址" min-width="160" show-overflow-tooltip />
        <el-table-column prop="cbfcysl" label="成员数量" width="80" align="center" />
        <el-table-column prop="lxdh" label="联系电话" width="120" />
        <el-table-column label="调查状态" width="100" align="center">
          <template #default="{ row }">
            <el-tag :type="surveyStatusTag(row.taskStatus)" size="small" effect="plain">{{ surveyStatusLabel(row.taskStatus) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="调查员" width="130" show-overflow-tooltip>
          <template #default="{ row }">
            <el-tooltip v-if="row.assignedToName" placement="top" :content="assigneeTooltip(row)">
              <span class="survey-assignee">{{ row.assignedToName }}</span>
            </el-tooltip>
            <el-tooltip v-else-if="row.investigatorName" placement="top" :content="`尚未分配归属人　实际录入：${row.investigatorName}`">
              <el-tag size="small" type="info" effect="plain">未分配</el-tag>
            </el-tooltip>
            <el-tag v-else size="small" type="info" effect="plain">未分配</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="260" fixed="right" class-name="survey-action-column">
          <template #default="{ row }">
            <div class="survey-row-actions">
              <el-tooltip v-if="isResultReadOnly(row)" placement="top" :content="readOnlyReason(row)">
                <el-button link type="warning" @click="openResult(row)">查看详情</el-button>
              </el-tooltip>
              <el-button v-else link type="primary" @click="openResult(row)">编辑</el-button>
              <el-button
                v-if="canManage && row.canWrite !== false && activeBatch?.status !== 'finished'"
                link
                type="danger"
                @click="handleDeleteTask(row)"
              >删除</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>

        <div class="pagination-wrap">
          <el-pagination
            :current-page="taskPage"
            :page-size="taskPageSize"
            :page-sizes="[20, 50, 100, 200]"
            :total="taskTotal"
            background
            layout="total, sizes, prev, pager, next, jumper"
            @current-change="handleTaskPageChange"
            @size-change="handleTaskPageSizeChange"
          />
        </div>
      </div>
    </div>

    <ContractorResultDialog
      ref="contractorResultDialog"
      v-model="resultVisible"
      :active-batch="activeBatch"
      :can-manage="canManage"
      :can-write="activeTaskCanWrite"
      :tasks="tasks"
      :active-region-code="activeRegionCode"
      :active-region-label="activeRegionLabel"
      @saved="onResultSaved"
      @confirmed="onResultSaved"
      @open-contractor="onOpenCreatedContractor"
    />
    <ContractorXlsImportDialog v-model="xlsImportVisible" :batch="activeBatch" @imported="refreshAfterChange" />
    <ContractorBatchMaintainDialog
      v-model="batchMaintainVisible"
      :batch="activeBatch"
      :contractors="selectedTasks"
      @updated="refreshAfterChange"
    />
    <ContractorExportDialog
      v-model="exportDialogVisible"
      :batch="activeBatch"
      :contractor-uids="selectedTasks.map((row) => row.contractorUid)"
      :total-count="taskTotal"
    />
    <ContractorLockDialog
      v-model="lockDialogVisible"
      :batch="activeBatch"
      :contractors="selectedTasks"
      @locked="onLocked"
    />
    <ContractorRelationDialog
      v-model="relationDialogVisible"
      :batch="activeBatch"
      @replaced="refreshAfterChange"
      @repaired="refreshAfterChange"
    />
    <TaskAssignDialog ref="taskAssignDialog" :active-batch="activeBatch" @assigned="refreshAfterChange" />
  </section>
</template>

<script setup>
import { computed, onMounted, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { Search } from "@element-plus/icons-vue";

import ContractorResultDialog from "../components/survey/view/ContractorResultDialog.vue";
import ContractorBatchMaintainDialog from "../components/survey/ContractorBatchMaintainDialog.vue";
import ContractorXlsImportDialog from "../components/survey/ContractorXlsImportDialog.vue";
import ContractorExportDialog from "../components/survey/ContractorExportDialog.vue";
import ContractorLockDialog from "../components/survey/ContractorLockDialog.vue";
import ContractorRelationDialog from "../components/survey/ContractorRelationDialog.vue";
import TaskAssignDialog from "../components/survey/view/TaskAssignDialog.vue";
import SurveyBatchPanel from "../components/survey/SurveyBatchPanel.vue";

import {
  deleteSurveyContractor,
  fetchCurrentSurveyBatch,
  fetchSurveyBatches,
  fetchSurveyTasks,
} from "../api/survey";
import { useAuthStore } from "../stores/auth";

const authStore = useAuthStore();
const canManage = computed(() => authStore.hasPermission("contractors.manage"));

const activeBatch = ref(null);
const batchPanelCollapsed = ref(false);
const batchPanelRef = ref(null);

const taskLoading = ref(false);
const tasks = ref([]);
const taskTotal = ref(0);
const taskPage = ref(1);
const taskPageSize = ref(50);
const taskKeyword = ref("");
const onlyUnsurveyed = ref(false);
const selectedTasks = ref([]);
const taskTableRef = ref(null);
const resultVisible = ref(false);
const activeTaskCanWrite = ref(true);
const contractorResultDialog = ref(null);
const xlsImportVisible = ref(false);
const batchMaintainVisible = ref(false);
const exportDialogVisible = ref(false);
const lockDialogVisible = ref(false);
const relationDialogVisible = ref(false);
const taskAssignDialog = ref(null);

const activeRegionCode = computed(() => activeBatch.value?.regionCode || "");
const activeRegionLabel = computed(() => activeBatch.value?.regionName || "");

function formatDateTime(value) { if (!value) return "-"; return String(value).replace("T", " ").slice(0, 19); }
function assigneeTooltip(row) {
  const parts = [];
  if (row?.assignedAt) parts.push(`分配时间：${formatDateTime(row.assignedAt)}`);
  if (row?.investigatorName && row.investigatorName !== row.assignedToName) parts.push(`实际录入：${row.investigatorName}`);
  return parts.join("　") || "已分配";
}

function buildRegionParams() {
  const regionCode = activeBatch.value?.regionCode;
  return regionCode ? { regionCode } : {};
}

// 批次切换（左侧面板点选）：回到第 1 页并重新加载该批次的承包户任务。
watch(activeBatch, () => {
  taskPage.value = 1;
  loadTasks();
});

// 「只看未调查」开关：走服务端过滤（surveyProgress=not_started），
// 而不是前端筛当前页——分页场景下前端筛只会筛出一页里的子集。
function handleUnsurveyedToggle() {
  taskPage.value = 1;
  loadTasks();
}

// 进入页面默认带出一个批次：优先「进入任务」记住的进行中批次，
// 其次最新进行中的批次，再次最新批次（全部结束时也不至于空白）。
onMounted(async () => {
  try {
    const { data } = await fetchCurrentSurveyBatch();
    const remembered = data.data;
    if (remembered?.id && remembered.status === "active") {
      activeBatch.value = remembered;
      return; // watch(activeBatch) 会触发首次加载
    }
  } catch { /* 没有记忆批次就走下面的兜底 */ }
  try {
    const { data } = await fetchSurveyBatches({ page: 1, page_size: 1, status: "active" });
    const active = data.data?.items?.[0];
    if (active?.id) {
      activeBatch.value = active;
      return;
    }
  } catch { /* 继续兜底 */ }
  try {
    const { data } = await fetchSurveyBatches({ page: 1, page_size: 1 });
    const latest = data.data?.items?.[0];
    if (latest?.id) activeBatch.value = latest;
  } catch { /* 没有批次就等用户手动选择 */ }
});

async function loadTasks() {
  if (!activeBatch.value) { tasks.value = []; taskTotal.value = 0; return; }
  taskLoading.value = true;
  try {
    const { data } = await fetchSurveyTasks(activeBatch.value.id, {
      page: taskPage.value,
      page_size: taskPageSize.value,
      keyword: taskKeyword.value || undefined,
      surveyProgress: onlyUnsurveyed.value ? "not_started" : undefined,
      ...buildRegionParams(),
    });
    tasks.value = data.data.items || [];
    taskTotal.value = Number(data.data.total || 0);
    selectedTasks.value = [];
    taskTableRef.value?.clearSelection();
    // 删除/重分配后当前页可能已空：自动回退一页，避免停在空页看不到数据。
    if (!tasks.value.length && taskTotal.value > 0 && taskPage.value > 1) {
      taskPage.value -= 1;
      return loadTasks();
    }
  } finally { taskLoading.value = false; }
}

function handleTaskSearch() {
  taskPage.value = 1;
  loadTasks();
}

function handleTaskPageChange(value) {
  taskPage.value = value;
  loadTasks();
}

function handleTaskPageSizeChange(value) {
  taskPageSize.value = value;
  taskPage.value = 1;
  loadTasks();
}

// 增删户 / 分合户 / 导入后，任务列表与左侧批次数一起刷新，
// 避免列表数量变了、批次卡片还停在旧值。
function refreshAfterChange() {
  loadTasks();
  batchPanelRef.value?.reload?.();
}

function handleSelectionChange(rows) {
  selectedTasks.value = rows || [];
}

// 改派入口：把勾选的承包户交给 TaskAssignDialog（分配 / 收回分配都走它）。
// 未勾选也能打开——弹窗里可切「整个批次」整批换人。
// 后端 assign_tasks 不校验调查状态，已确认/已跳过的户也能被改派，
// 新调查员对这些户只读——与锁定/解锁、批量维护同一批操作习惯，不在前端额外拦截。
function openAssign() {
  if (!activeBatch.value) return;
  taskAssignDialog.value.open(selectedTasks.value);
}

// 调查状态标签（承包方管理列表「调查状态」列）。
// ⛔ 文案与手机端 MobileTaskListView 的 STATUS_LABELS、后端 dashboard_repository
//    的 TASK_STATUS_META 同源；「未调查」只有 not_started（已调查含已确认，
//    与批次卡片 surveyedCount / 后端 surveySummary 的口径一致）。
const TASK_STATUS_LABELS = {
  not_started: "未调查",
  not_surveyed: "未调查",
  surveyed: "已调查",
  changed: "有变化",
  unchanged: "无变化",
  confirmed: "已确认",
  skipped: "已跳过",
  deregistered: "已注销",
};

function surveyStatusLabel(status) {
  return TASK_STATUS_LABELS[status] || status || "未调查";
}

function surveyStatusTag(status) {
  if (status === "confirmed") return "success";
  if (status === "skipped") return "info";
  if (status === "not_started" || !status) return "info";
  return "primary";
}

function isResultReadOnly(row) {
  return row?.canWrite === false || row?.isLocked || row?.taskStatus === "confirmed";
}

function readOnlyReason(row) {
  if (row?.isLocked) return "该承包方已锁定，请先解锁后再编辑";
  if (row?.taskStatus === "confirmed") return "该承包方调查结果已确认，请先撤回确认后再编辑";
  if (row?.assignedToName) return `已分配给${row.assignedToName}，只能查看详细信息`;
  return "尚未分配调查员，只能查看详细信息";
}

function openResult(row) {
  activeTaskCanWrite.value = row?.canWrite !== false;
  contractorResultDialog.value.openForResult(activeBatch.value, row);
}
function openCreateContractor() { if (!activeBatch.value) return; activeTaskCanWrite.value = true; contractorResultDialog.value.openForCreate(activeBatch.value); }
function onResultSaved() { refreshAfterChange(); }
function onLocked() {
  selectedTasks.value = [];
  taskTableRef.value?.clearSelection();
  loadTasks();
}

async function onOpenCreatedContractor(target) {
  if (!activeBatch.value || !target) return;
  await loadTasks();
  batchPanelRef.value?.reload?.();
  let row = tasks.value.find((t) => target.contractorUid && t.contractorUid === target.contractorUid)
    || tasks.value.find((t) => target.cbfbm && t.cbfbm === target.cbfbm);
  if (!row) {
    try {
      const { data } = await fetchSurveyTasks(activeBatch.value.id, { page: 1, page_size: 20, keyword: target.cbfbm || undefined, ...buildRegionParams() });
      const items = data.data.items || [];
      row = items.find((t) => t.contractorUid === target.contractorUid) || items[0];
    } catch { /* 查询失败就落到下面那句提示 */ }
  }
  if (row) { openResult(row); return; }
  ElMessage.warning(`新承包方「${target.cbfmc || target.cbfbm || ""}」已生成，但不在当前任务列表筛选结果中，请按编码 ${target.cbfbm || ""} 搜索。`);
}

async function handleDeleteTask(row) {
  if (!activeBatch.value || !row?.contractorUid) return;
  // 与 CS 版一致：删除按钮常显，但已锁定/已确认的承包方点击后拦截。
  if (row.isLocked) {
    ElMessage.warning("承包方已锁定，请先解锁后再删除");
    return;
  }
  if (row.taskStatus === "confirmed") {
    ElMessage.warning("承包方已确认（锁定），请先在编辑中撤回确认后再删除");
    return;
  }
  try {
    await ElMessageBox.confirm(
      `删除承包方「${row.cbfmc || row.cbfbm || ""}」会关联删除成员、地块、合同等信息，确定删除？`,
      "删除承包方",
      { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" },
    );
  } catch {
    return; // 用户取消
  }
  try {
    await deleteSurveyContractor(activeBatch.value.id, row.contractorUid);
    ElMessage.success("承包方已删除");
    await loadTasks();
    batchPanelRef.value?.reload?.();
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || "删除承包方失败");
  }
}
</script>

<style scoped>

/* 左侧调查批次面板 + 承包户任务列表的双栏布局。 */
.survey-contractor-empty {
  flex: 1 1 auto;
  display: flex;
  align-items: center;
  justify-content: center;
}

.survey-contractor-body {
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  display: grid;
  grid-template-columns: 280px minmax(0, 1fr);
  gap: 12px;
  overflow: hidden;
}

.survey-contractor-body.is-batch-collapsed {
  grid-template-columns: 42px minmax(0, 1fr);
}

.survey-contractor-main {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

@media (max-width: 960px) {
  .survey-contractor-body {
    grid-template-columns: 1fr;
    overflow: visible;
  }
}

.survey-contractor-page {
  min-height: 0;
}

.lock-tag {
  margin-left: 6px;
}

.unsurveyed-filter {
  margin-left: 4px;
  white-space: nowrap;
}
</style>
