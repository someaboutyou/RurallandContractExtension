<template>
  <!-- 字段级农户纠错角标：挂在被纠错字段输入框右上角，点击弹出建议值与处理按钮。
         口径与顶部横幅（ContractorResultDialog）同源：采用/不改了 交由父级统一处理。 -->
  <el-popover
    v-if="corrections.length"
    placement="bottom-end"
    :width="330"
    trigger="click"
    popper-class="fc-mark-popper"
  >
    <template #reference>
      <span class="fc-mark" :title="'农户纠错待处理（' + corrections.length + '条）'" @click.stop>纠{{ corrections.length > 1 ? corrections.length : "" }}</span>
    </template>
    <div class="fc-pop">
      <div class="fc-pop__title">农户纠错建议（来自扫码门户）</div>
      <div v-for="c in corrections" :key="c.id" class="fc-pop__item">
        <div class="fc-pop__values">
          当前值：<span class="fc-pop__old">{{ c.oldValue || "（空）" }}</span>
          → 农户建议：<b>{{ c.newValue }}</b>
        </div>
        <div v-if="c.reason" class="fc-pop__reason">农户说明：{{ c.reason }}</div>
        <div class="fc-pop__actions">
          <el-button size="small" type="primary" plain @click="emit('adopt', c)">采用</el-button>
          <el-button size="small" plain @click="emit('reject', c)">不改了</el-button>
        </div>
      </div>
    </div>
  </el-popover>
</template>

<script setup>
defineProps({
  /** 同一字段的待处理纠错列表（来自承包方调查录入弹窗的 pendingCorrections） */
  corrections: { type: Array, default: () => [] },
});

const emit = defineEmits(["adopt", "reject"]);
</script>

<style scoped>
.fc-mark {
  position: absolute;
  top: -9px;
  right: -6px;
  z-index: 6;
  background: #f56c6c;
  color: #fff;
  font-size: 11px;
  line-height: 1;
  padding: 3px 6px;
  border-radius: 9px;
  cursor: pointer;
  box-shadow: 0 1px 4px rgba(245, 108, 108, 0.45);
  user-select: none;
}
.fc-mark:hover {
  background: #f78989;
}
.fc-pop__title {
  font-size: 13px;
  font-weight: 600;
  color: #303133;
  margin-bottom: 8px;
}
.fc-pop__item {
  padding: 8px 0;
  border-top: 1px solid #ebeef5;
}
.fc-pop__values {
  font-size: 12.5px;
  color: #606266;
  line-height: 1.5;
  word-break: break-all;
}
.fc-pop__old {
  color: #909399;
}
.fc-pop__values b {
  color: #1d72d2;
}
.fc-pop__reason {
  margin-top: 4px;
  font-size: 12px;
  color: #909399;
  line-height: 1.5;
}
.fc-pop__actions {
  margin-top: 6px;
  display: flex;
  gap: 0;
}
</style>
