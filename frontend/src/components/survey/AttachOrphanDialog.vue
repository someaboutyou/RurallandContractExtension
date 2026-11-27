<template>
  <el-dialog
    v-model="visible"
    title="挂接到承包户"
    width="720px"
    top="8vh"
    destroy-on-close
    append-to-body
    @closed="handleClosed"
  >
    <el-alert
      title="以下地块当前未挂接到任何承包户（承包地块清单里不可见）。选择目标承包户后确认，即补建归属关系；误挂接可用承包户调查页的「移除地块」撤回。"
      type="warning"
      :closable="false"
      show-icon
      class="dialog-alert"
    />

    <el-table :data="orphanRows" size="small" border max-height="220" class="orphan-table">
      <el-table-column prop="dkmc" label="地块名称" min-width="160" show-overflow-tooltip />
      <el-table-column prop="dkbm" label="地块编码" min-width="190" show-overflow-tooltip />
      <el-table-column label="实测面积(亩)" width="110" align="right">
        <template #default="{ row }">{{ formatArea(row.scmj) }}</template>
      </el-table-column>
    </el-table>

    <el-form label-position="top" class="attach-form">
      <el-form-item label="目标承包户" required>
        <el-select
          v-model="targetContractorUid"
          filterable
          :loading="loadingTargets"
          placeholder="搜索承包方名称 / 编码"
          style="width: 100%"
        >
          <el-option
            v-for="task in targetOptions"
            :key="task.contractorUid"
            :label="`${task.cbfmc || ''}（${task.cbfbm || ''}）`"
            :value="task.contractorUid"
          />
        </el-select>
      </el-form-item>
      <el-form-item label="挂接原因">
        <el-input
          v-model="reason"
          type="textarea"
          :rows="2"
          placeholder="说明本次挂接的原因（可留空）"
          maxlength="500"
          show-word-limit
        />
      </el-form-item>
    </el-form>

    <template #footer>
      <el-button @click="visible = false">取消</el-button>
      <el-button type="primary" :loading="submitting" :disabled="!canSubmit" @click="handleSubmit">
        确认挂接
      </el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { computed, ref } from "vue";
import { ElMessage } from "element-plus";

import { attachOrphanParcels } from "../../api/survey";
import { fetchAllBatchTasks } from "../../utils/surveyCandidates";
import { sqmToMu } from "../../utils/areaUnits";

const props = defineProps({
  batchId: { type: Number, default: null },
});

const emit = defineEmits(["done", "closed"]);

const visible = ref(false);
const submitting = ref(false);
const loadingTargets = ref(false);
const orphanRows = ref([]);
const targetOptions = ref([]);
const targetContractorUid = ref("");
const reason = ref("");

const canSubmit = computed(() => Boolean(targetContractorUid.value) && orphanRows.value.length > 0);

function formatArea(sqm) {
  const mu = sqmToMu(Number(sqm));
  return Number.isFinite(mu) && Number(sqm) ? mu.toFixed(2) : "-";
}

function resetForm() {
  targetContractorUid.value = "";
  reason.value = "";
}

async function refreshTargetOptions() {
  if (!props.batchId) {
    targetOptions.value = [];
    return;
  }
  loadingTargets.value = true;
  try {
    // 挂接不限定村组（孤儿地块可能来自任何组），候选池 = 全批次承包户。
    targetOptions.value = await fetchAllBatchTasks(props.batchId);
  } catch {
    targetOptions.value = [];
    ElMessage.warning("候选承包户加载失败，请刷新后重试");
  } finally {
    loadingTargets.value = false;
  }
}

/** rows：ParcelOverviewView 勾选的「未挂接地块」行（含 dkbm / dkmc / scmj）。 */
async function open(rows) {
  orphanRows.value = (rows || []).filter((row) => row?.dkbm);
  if (!orphanRows.value.length) {
    ElMessage.warning("请先勾选要挂接的地块");
    return;
  }
  resetForm();
  visible.value = true;
  await refreshTargetOptions();
}

function handleClosed() {
  orphanRows.value = [];
  targetOptions.value = [];
  emit("closed");
}

async function handleSubmit() {
  if (!canSubmit.value) {
    ElMessage.warning("请选择目标承包户");
    return;
  }
  if (!props.batchId) {
    ElMessage.warning("请先选择调查批次");
    return;
  }
  submitting.value = true;
  try {
    await attachOrphanParcels(props.batchId, targetContractorUid.value, {
      dkbms: orphanRows.value.map((row) => row.dkbm),
      reason: reason.value.trim() || undefined,
    });
    ElMessage.success(`已挂接 ${orphanRows.value.length} 个地块`);
    visible.value = false;
    emit("done");
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || "挂接失败");
  } finally {
    submitting.value = false;
  }
}

defineExpose({ open });
</script>

<style scoped>
.dialog-alert {
  margin-bottom: 12px;
}

.orphan-table {
  margin-bottom: 12px;
}

.attach-form {
  margin-top: 4px;
}

.attach-form :deep(.el-form-item) {
  margin-bottom: 14px;
}
</style>
