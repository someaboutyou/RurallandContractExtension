<template>
  <van-popup teleport="body"
    :show="show"
    position="bottom"
    :style="{ height: '92%' }"
    :close-on-click-overlay="false"
    @update:show="onShowChange"
  >
    <div class="m-img-editor">
      <div class="m-img-editor__bar">
        <span class="m-img-editor__title">图片校正</span>
        <van-button size="small" plain icon="replay" @click="rotateBy(-90)">左转</van-button>
        <van-button size="small" plain icon="revoke" @click="rotateBy(90)">右转</van-button>
        <van-button size="small" plain @click="reset">重置</van-button>
      </div>

      <!-- 裁剪画布：图随旋转角整体转动，手指拖拽画裁剪框 -->
      <div
        ref="stageRef"
        class="m-img-editor__stage"
        @pointerdown="onPointerDown"
        @pointermove="onPointerMove"
        @pointerup="onPointerUp"
        @pointercancel="onPointerUp"
      >
        <img ref="imgRef" :src="objectUrl" class="m-img-editor__img" :style="imgStyle" alt="待校正图片" />
        <div
          v-if="crop"
          class="m-img-editor__crop"
          :style="cropStyle"
        ></div>
        <div v-if="!crop" class="m-img-editor__tip">在图上拖拽出要保留的区域（不拖则整图保留）</div>
      </div>

      <div class="m-img-editor__foot">
        <van-button block plain @click="onCancel">取消</van-button>
        <van-button block type="primary" :loading="processing" @click="onConfirm">确认使用</van-button>
      </div>
    </div>
  </van-popup>
</template>

<script setup>
/**
 * 图片裁剪/旋转校正器（参考农地通 sj_correct「裁剪旋转」交互）。
 *
 * 用法：拍照/选图后、上传前弹层编辑，确认后返回新的 photo
 * （{ blob, fileName, previewUrl }，结构与 native/camera.js 的 takePhoto 一致），
 * 取消则返回 null。证件自动扫描（OcrScanOverlay）链路不走这里——
 * 几何校验依赖原始取景帧，人工裁剪会破坏它的方向判定。
 *
 * 实现要点：
 * - 旋转用 CSS transform 展示，**导出时才真正绘制**：先把原图按角度画进
 *   旋转画布（尺寸 = 展示尺寸），再按展示坐标系里的裁剪框直接 drawImage 裁出
 *   —— 不需要做"展示坐标 → 原图像素"的反变换，四种角度共用一套裁剪框逻辑。
 * - 裁剪框存展示像素坐标（相对 img 元素），用 pointer 事件拖拽，
 *   支持触屏与鼠标；mask 用超大 box-shadow 实现。
 */
import { computed, ref, watch } from "vue";
import { VanButton, VanPopup, showToast } from "../ui.js";

const props = defineProps({
  show: { type: Boolean, default: false },
  /** takePhoto 的返回值：{ blob, fileName, previewUrl } */
  photo: { type: Object, default: null },
});
const emit = defineEmits(["update:show", "confirm"]);

const stageRef = ref(null);
const imgRef = ref(null);
const objectUrl = ref("");
const rotation = ref(0); // 0/90/180/270，顺时针
const crop = ref(null); // { x, y, w, h } 展示像素坐标；null = 未框选
const processing = ref(false);
const natural = ref(null); // { w, h } 原图尺寸
/** 拖拽起点（相对 img 元素），null = 未在拖拽 */
let dragStart = null;

const imgStyle = computed(() => ({
  transform: `rotate(${rotation.value}deg)`,
}));

const cropStyle = computed(() => {
  if (!crop.value) return {};
  const { x, y, w, h } = crop.value;
  return {
    left: `${x}px`,
    top: `${y}px`,
    width: `${w}px`,
    height: `${h}px`,
  };
});

function onShowChange(value) {
  emit("update:show", value);
}

/** 展示尺寸：原图按角度旋转后的宽高 */
function displaySize() {
  if (!natural.value) return null;
  const swapped = rotation.value % 180 !== 0;
  const scale = displayScale();
  const w = (swapped ? natural.value.h : natural.value.w) * scale;
  const h = (swapped ? natural.value.w : natural.value.h) * scale;
  return { w, h };
}

/** img 元素在页面上的展示缩放（CSS 限定了 max-width/max-height，实际渲染可能缩小） */
function displayScale() {
  const img = imgRef.value;
  if (!img || !natural.value) return 1;
  const rect = img.getBoundingClientRect();
  const base = rotation.value % 180 !== 0 ? natural.value.h : natural.value.w;
  // rect 是旋转后的包围盒：横图转 90° 后 rect 宽对应原图高
  const shown = rotation.value % 180 !== 0 ? rect.height : rect.width;
  return base > 0 ? Math.min(1, shown / base) : 1;
}

function rotateBy(delta) {
  rotation.value = (rotation.value + delta + 360) % 360;
  crop.value = null; // 角度变了旧框不可信
}

function reset() {
  rotation.value = 0;
  crop.value = null;
}

function pointInImage(event) {
  const img = imgRef.value;
  if (!img) return null;
  // 旋转 90°/270° 时 getBoundingClientRect 是旋转后的包围盒，
  // 但 pointer 坐标要换算回未旋转的元素坐标系
  const rect = img.getBoundingClientRect();
  const cx = rect.left + rect.width / 2;
  const cy = rect.top + rect.height / 2;
  let dx = event.clientX - cx;
  let dy = event.clientY - cy;
  const angle = rotation.value % 360;
  if (angle === 90) {
    [dx, dy] = [dy, -dx];
  } else if (angle === 180) {
    [dx, dy] = [-dx, -dy];
  } else if (angle === 270) {
    [dx, dy] = [-dy, dx];
  }
  const halfW = (img.clientWidth || rect.width) / 2;
  const halfH = (img.clientHeight || rect.height) / 2;
  return { x: dx + halfW, y: dy + halfH };
}

function onPointerDown(event) {
  if (!imgRef.value) return;
  event.currentTarget.setPointerCapture?.(event.pointerId);
  const point = pointInImage(event);
  if (!point) return;
  dragStart = point;
  crop.value = { x: point.x, y: point.y, w: 0, h: 0 };
}

function onPointerMove(event) {
  if (!dragStart) return;
  const point = pointInImage(event);
  if (!point) return;
  const img = imgRef.value;
  const maxX = img.clientWidth;
  const maxY = img.clientHeight;
  const x = Math.max(0, Math.min(dragStart.x, point.x, maxX));
  const y = Math.max(0, Math.min(dragStart.y, point.y, maxY));
  const x2 = Math.min(maxX, Math.max(dragStart.x, point.x));
  const y2 = Math.min(maxY, Math.max(dragStart.y, point.y));
  crop.value = { x, y, w: x2 - x, h: y2 - y };
}

function onPointerUp() {
  dragStart = null;
  if (crop.value && (crop.value.w < 12 || crop.value.h < 12)) {
    crop.value = null; // 误触：太小当没框选
  }
}

/** 加载原图并按当前展示坐标导出裁剪结果 */
async function exportBlob() {
  const img = imgRef.value;
  if (!img || !natural.value) return null;
  const swapped = rotation.value % 180 !== 0;
  const rotW = swapped ? natural.value.h : natural.value.w;
  const rotH = swapped ? natural.value.w : natural.value.h;
  const scale = displayScale();

  // 1) 旋转画布：原图完整绘入（展示缩放后的分辨率，与所见一致）
  const rotCanvas = document.createElement("canvas");
  rotCanvas.width = Math.round(rotW * scale);
  rotCanvas.height = Math.round(rotH * scale);
  const ctx = rotCanvas.getContext("2d");
  ctx.save();
  ctx.translate(rotCanvas.width / 2, rotCanvas.height / 2);
  ctx.rotate((rotation.value * Math.PI) / 180);
  ctx.scale(scale, scale);
  ctx.drawImage(img, -natural.value.w / 2, -natural.value.h / 2, natural.value.w, natural.value.h);
  ctx.restore();

  // 2) 裁剪：无框选 = 整图；有框选按展示坐标等比放大回旋转画布坐标
  let outCanvas = rotCanvas;
  if (crop.value && crop.value.w >= 12 && crop.value.h >= 12) {
    const sx = crop.value.x / scale;
    const sy = crop.value.y / scale;
    const sw = crop.value.w / scale;
    const sh = crop.value.h / scale;
    outCanvas = document.createElement("canvas");
    outCanvas.width = Math.round(sw);
    outCanvas.height = Math.round(sh);
    outCanvas
      .getContext("2d")
      .drawImage(rotCanvas, sx, sy, sw, sh, 0, 0, outCanvas.width, outCanvas.height);
  }

  return new Promise((resolve) => {
    outCanvas.toBlob((blob) => resolve(blob), "image/jpeg", 0.85);
  });
}

async function onConfirm() {
  if (!props.photo || !natural.value) {
    onShowChange(false);
    return;
  }
  processing.value = true;
  try {
    const blob = await exportBlob();
    if (!blob) {
      showToast("图片处理失败，请重试");
      return;
    }
    emit("confirm", {
      blob,
      fileName: props.photo.fileName,
      previewUrl: URL.createObjectURL(blob),
    });
    onShowChange(false);
  } finally {
    processing.value = false;
  }
}

function onCancel() {
  emit("confirm", null); // 取消 = 丢弃本次拍摄
  onShowChange(false);
}

watch(
  () => [props.show, props.photo],
  ([show, photo]) => {
    if (show && photo?.blob) {
      rotation.value = 0;
      crop.value = null;
      natural.value = null;
      if (objectUrl.value) URL.revokeObjectURL(objectUrl.value);
      objectUrl.value = URL.createObjectURL(photo.blob);
      const probe = new Image();
      probe.onload = () => {
        natural.value = { w: probe.naturalWidth, h: probe.naturalHeight };
      };
      probe.src = objectUrl.value;
    } else if (!show && objectUrl.value) {
      URL.revokeObjectURL(objectUrl.value);
      objectUrl.value = "";
    }
  },
  { immediate: true },
);
</script>

<style scoped>
.m-img-editor {
  display: flex;
  flex-direction: column;
  height: 100%;
  background: #1f2430;
}

.m-img-editor__bar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 14px;
  background: #fff;
}

.m-img-editor__title {
  flex: 1;
  font-size: 15px;
  font-weight: 600;
  color: #323233;
}

.m-img-editor__stage {
  position: relative;
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  touch-action: none;
}

.m-img-editor__img {
  max-width: 100%;
  max-height: 100%;
  user-select: none;
  -webkit-user-drag: none;
}

.m-img-editor__crop {
  position: absolute;
  border: 2px solid #1989fa;
  box-shadow: 0 0 0 9999px rgba(0, 0, 0, 0.55);
  pointer-events: none;
}

.m-img-editor__tip {
  position: absolute;
  bottom: 16px;
  left: 50%;
  transform: translateX(-50%);
  padding: 6px 12px;
  font-size: 12px;
  color: #fff;
  background: rgba(0, 0, 0, 0.6);
  border-radius: 999px;
  white-space: nowrap;
  pointer-events: none;
}

.m-img-editor__foot {
  display: flex;
  gap: 12px;
  padding: 12px 14px calc(12px + env(safe-area-inset-bottom));
  background: #fff;
}
</style>
