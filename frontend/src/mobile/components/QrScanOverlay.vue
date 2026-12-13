<template>
  <div class="qr-scan">
    <!-- 实时相机预览（Capacitor WebView 已验证：getUserMedia 走系统相机权限） -->
    <video ref="videoRef" class="qr-scan__video" autoplay playsinline muted />

    <!-- 取景框 + 暗角遮罩 + 上下流动的扫描线 -->
    <div class="qr-scan__center">
      <div ref="frameRef" class="qr-scan__frame" :class="{ 'qr-scan__frame--ok': success }">
        <span class="qr-scan__corner qr-scan__corner--tl" />
        <span class="qr-scan__corner qr-scan__corner--tr" />
        <span class="qr-scan__corner qr-scan__corner--bl" />
        <span class="qr-scan__corner qr-scan__corner--br" />
        <div v-if="!success" class="qr-scan__laser" />
        <div v-if="success" class="qr-scan__ok">✓</div>
      </div>
      <p class="qr-scan__hint" :class="{ 'qr-scan__hint--ok': success }">{{ hint }}</p>
    </div>

    <div class="qr-scan__topbar">
      <button class="qr-scan__close" aria-label="关闭" @click="close">✕</button>
      <span class="qr-scan__title">扫码填入服务器地址</span>
    </div>

    <div class="qr-scan__bottom">
      <button class="qr-scan__fallback" @click="emit('fallback')">拍照识别</button>
      <p class="qr-scan__tip">把二维码放进框内，识别后自动填入</p>
    </div>
  </div>
</template>

<script setup>
/**
 * 二维码实时扫描层：替代「调起系统拍照 → 手动确认 → JS 解码」的两步操作。
 *
 * 全 JS、零原生改动（随热更发布）：
 * - getUserMedia 起实时预览（与 OcrScanOverlay 证件扫描同一条已真机验证的链路）；
 * - 每 ~160ms 取一帧降采样到 560px 宽，jsQR 解码；
 * - 解出文本交给父组件 verify()：是服务器地址 → 振动 + 绿色确认 → 自动关闭回填；
 *   不是 → 记住该文本不再重复提示，继续扫（避免对着无关二维码反复弹 toast）。
 *
 * 摄像头打不开（未授权 / H5 非安全上下文）时 emit("fallback")，由父组件降级到拍照识别。
 */
import { computed, onMounted, onUnmounted, ref } from "vue";
import { showToast } from "../ui.js";

const props = defineProps({
  /** async (text) => boolean；返回 true 表示识别成功，扫描层自动关闭 */
  verify: { type: Function, required: true },
});
const emit = defineEmits(["close", "fallback"]);

const SAMPLE_INTERVAL = 160; // 解码节拍 ms
const SAMPLE_W = 560; // 采样宽度：太小认不出密二维码，太大拖慢帧率
const REJECT_COOLDOWN = 700;

const videoRef = ref(null);
const frameRef = ref(null);
const success = ref(false);
const hint = computed(() => (success.value ? "已识别，正在填入…" : "正在识别二维码…"));

let stream = null;
let timer = null;
let sampleCtx = null;
let jsQR = null;
let stopped = false;
let busy = false;
const ignored = new Set();

onMounted(start);
onUnmounted(stop);

function close() {
  stop();
  emit("close");
}

function stop() {
  stopped = true;
  if (timer) clearTimeout(timer);
  timer = null;
  if (stream) {
    stream.getTracks().forEach((track) => track.stop());
    stream = null;
  }
}

async function start() {
  try {
    // 解码器先加载（独立 chunk，命中缓存后几乎零延迟），再开摄像头
    const module = await import("jsqr");
    jsQR = module.default || module.jsQR || module;
    stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: "environment", width: { ideal: 1280 }, height: { ideal: 720 } },
      audio: false,
    });
  } catch (error) {
    showToast("无法打开相机，已改用拍照识别");
    emit("fallback");
    return;
  }
  if (stopped) {
    stop();
    return;
  }
  const video = videoRef.value;
  video.srcObject = stream;
  try {
    await video.play();
  } catch {
    /* autoplay 被拦时循环里 readyState 会兜底 */
  }
  schedule();
}

function schedule() {
  if (stopped) return;
  timer = setTimeout(() => {
    void scanOnce();
  }, SAMPLE_INTERVAL);
}

async function scanOnce() {
  if (stopped) {
    stop();
    return;
  }
  const video = videoRef.value;
  if (!busy && video && video.readyState >= 2 && video.videoWidth) {
    const w = SAMPLE_W;
    const h = Math.round((w * video.videoHeight) / video.videoWidth);
    if (!sampleCtx || sampleCtx.canvas.width !== w || sampleCtx.canvas.height !== h) {
      const canvas = document.createElement("canvas");
      canvas.width = w;
      canvas.height = h;
      sampleCtx = canvas.getContext("2d", { willReadFrequently: true });
    }
    sampleCtx.drawImage(video, 0, 0, w, h);
    const { data } = sampleCtx.getImageData(0, 0, w, h);
    let result = null;
    try {
      // 服务器地址二维码是白底黑码；两种尝试都开，容忍手机屏翻拍造成的反色
      result = jsQR(data, w, h, { inversionAttempts: "attemptBoth" });
    } catch {
      /* 单帧解码失败就跳过，不影响续扫 */
    }
    if (result?.data) {
      busy = true;
      await handleResult(result.data);
      busy = false;
    }
  }
  schedule();
}

async function handleResult(text) {
  if (stopped || ignored.has(text)) return;
  let ok = false;
  try {
    ok = (await props.verify(text)) === true;
  } catch {
    ok = false;
  }
  if (stopped) return;
  if (ok) {
    success.value = true;
    try {
      navigator.vibrate?.(60);
    } catch {
      /* 无振动权限则静默 */
    }
    stop();
    setTimeout(() => emit("close"), 260); // 留一瞬绿色确认反馈
    return;
  }
  ignored.add(text);
  showToast({ message: "识别到的不是服务器地址，请对准控制中心出示的二维码", duration: 2000 });
  await sleep(REJECT_COOLDOWN);
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}
</script>

<style scoped>
.qr-scan {
  position: fixed;
  inset: 0;
  z-index: 3000;
  background: #05070a;
}

.qr-scan__video {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.qr-scan__center {
  position: absolute;
  left: 50%;
  top: 45%;
  transform: translate(-50%, -50%);
  display: flex;
  flex-direction: column;
  align-items: center;
  pointer-events: none;
}

.qr-scan__frame {
  position: relative;
  width: min(72vw, 56vh, 340px);
  aspect-ratio: 1;
  border-radius: 14px;
  box-shadow: 0 0 0 100vmax rgba(0, 0, 0, 0.55);
  overflow: hidden;
  transition: box-shadow 0.2s;
}

.qr-scan__frame--ok {
  box-shadow: 0 0 0 100vmax rgba(0, 0, 0, 0.55), 0 0 0 3px #07c160 inset;
}

.qr-scan__corner {
  position: absolute;
  width: 30px;
  height: 30px;
  border: 3px solid #07c160;
  z-index: 2;
}

.qr-scan__corner--tl { left: 0; top: 0; border-right: none; border-bottom: none; border-top-left-radius: 14px; }
.qr-scan__corner--tr { right: 0; top: 0; border-left: none; border-bottom: none; border-top-right-radius: 14px; }
.qr-scan__corner--bl { left: 0; bottom: 0; border-right: none; border-top: none; border-bottom-left-radius: 14px; }
.qr-scan__corner--br { right: 0; bottom: 0; border-left: none; border-top: none; border-bottom-right-radius: 14px; }

/* 上下往复的扫描光线：中间一条亮线 + 上下渐隐的红色光晕 */
.qr-scan__laser {
  position: absolute;
  left: 0;
  right: 0;
  height: 52px;
  top: 0;
  background: linear-gradient(180deg, rgba(255, 77, 79, 0) 0%, rgba(255, 77, 79, 0.45) 42%, rgba(255, 77, 79, 0.75) 50%, rgba(255, 77, 79, 0.45) 58%, rgba(255, 77, 79, 0) 100%);
  animation: qr-scan-move 2.6s ease-in-out infinite alternate;
  pointer-events: none;
}

.qr-scan__laser::after {
  content: "";
  position: absolute;
  left: 0;
  right: 0;
  top: 50%;
  height: 2px;
  background: #ff4d4f;
  box-shadow: 0 0 10px 2px rgba(255, 77, 79, 0.8);
}

@keyframes qr-scan-move {
  0% { top: 0; }
  100% { top: calc(100% - 52px); }
}

.qr-scan__ok {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(7, 193, 96, 0.25);
  color: #fff;
  font-size: 72px;
  font-weight: 700;
}

.qr-scan__hint {
  margin: 18px 0 0;
  padding: 6px 14px;
  max-width: 80vw;
  border-radius: 999px;
  background: rgba(0, 0, 0, 0.55);
  color: #fff;
  font-size: 14px;
  white-space: nowrap;
}

.qr-scan__hint--ok {
  background: rgba(7, 193, 96, 0.85);
}

.qr-scan__topbar {
  position: absolute;
  top: calc(env(safe-area-inset-top, 0px) + 10px);
  left: 0;
  right: 0;
  display: flex;
  align-items: center;
  padding: 0 14px;
}

.qr-scan__title {
  flex: 1;
  text-align: center;
  color: #fff;
  font-size: 16px;
}

.qr-scan__close {
  width: 34px;
  height: 34px;
  border: none;
  border-radius: 50%;
  background: rgba(0, 0, 0, 0.45);
  color: #fff;
  font-size: 16px;
  line-height: 1;
}

.qr-scan__bottom {
  position: absolute;
  left: 0;
  right: 0;
  bottom: calc(env(safe-area-inset-bottom, 0px) + 20px);
  display: flex;
  flex-direction: column;
  align-items: center;
}

.qr-scan__fallback {
  padding: 8px 20px;
  border: 1px solid rgba(255, 255, 255, 0.5);
  border-radius: 999px;
  background: rgba(0, 0, 0, 0.35);
  color: #fff;
  font-size: 13px;
}

.qr-scan__tip {
  margin: 10px 0 0;
  color: rgba(255, 255, 255, 0.85);
  font-size: 13px;
}
</style>
