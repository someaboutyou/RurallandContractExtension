<template>
  <div class="fpm-page">
    <header class="fpm-header">
      <button class="fpm-back" @click="goBack">← 返回</button>
      <div class="fpm-title">
        <div class="fpm-title__name">{{ info.dkmc || "地块位置" }}</div>
        <div class="fpm-title__meta" v-if="info.scmj">实测面积：{{ info.scmj }} 亩</div>
      </div>
    </header>

    <div class="fpm-map-wrap">
      <div ref="mapEl" class="fpm-map"></div>
      <div v-if="error" class="fpm-load-error">{{ error }}</div>
      <!-- 历史绘制回显：曾提交过位置纠错时展示状态 -->
      <div v-if="historyStatus" class="fpm-history-chip">您提交的位置纠错：{{ historyStatus }} · 蓝色虚线为当时所画位置</div>

      <!-- 中心准星：绘制时以屏幕正中心为“笔尖”，拖动地图选点 -->
      <div v-if="drawing" class="fpm-crosshair">
        <svg width="44" height="44" viewBox="0 0 44 44">
          <circle cx="22" cy="22" r="9" fill="none" stroke="#1d72d2" stroke-width="2" />
          <circle cx="22" cy="22" r="2.5" fill="#1d72d2" />
          <path d="M22 2v9M22 33v9M2 22h9M33 22h9" stroke="#1d72d2" stroke-width="2" />
        </svg>
      </div>

      <!-- 绘制工具条：撤销 / 中心加点 / 完成（参考 App 新增地块） -->
      <div v-if="drawing" class="fpm-toolbar">
        <button class="fpm-tool fpm-tool--undo" title="撤销上一点" @click="undoPoint">
          <svg width="24" height="24" viewBox="0 0 24 24" fill="none">
            <path d="M8 5L3 10l5 5" stroke="#fff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" />
            <path d="M3 10h9a6 6 0 0 1 0 12h-3" stroke="#fff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
        </button>
        <button class="fpm-tool fpm-tool--point" title="在地图中心加点" @click="addCenterPoint">
          <svg width="26" height="26" viewBox="0 0 26 26">
            <circle cx="13" cy="13" r="7" fill="none" stroke="#fff" stroke-width="2.5" />
            <circle cx="13" cy="13" r="2.8" fill="#fff" />
          </svg>
        </button>
        <button class="fpm-tool fpm-tool--done" title="完成绘制" :disabled="sketchCount < 3" @click="finishDraw">
          <svg width="26" height="26" viewBox="0 0 26 26" fill="none">
            <path d="M5 14l6 6L21 8" stroke="#fff" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" />
          </svg>
        </button>
      </div>

      <!-- 入口按钮：非绘制态显示 -->
      <div class="fpm-actions" v-if="!drawing && !drawnFeature">
        <button class="fpm-act-btn" :disabled="locationPending" @click="startDraw">
          {{ locationPending ? "已有待处理的位置纠错" : "位置有误？画出正确位置" }}
        </button>
      </div>
    </div>

    <!-- 绘制完成后的提交抽屉 -->
    <div v-if="drawnFeature" class="fpm-edit">
      <div class="fpm-edit__bar">
        <div class="fpm-edit__title">提交位置纠错</div>
        <button class="fpm-edit__close" @click="clearDrawn">✕</button>
      </div>
      <div class="fpm-edit__old">已画出 {{ info.dkmc || "该地块" }} 的新位置（蓝色区域），调查员将按此核实修正</div>
      <textarea v-model="reason" class="fpm-textarea" placeholder="为什么位置有错？（必填，例如：画的是现在实际种的地）"></textarea>
      <div class="fpm-btn-row">
        <button class="fpm-btn fpm-btn--ghost" @click="clearDrawn">重新画</button>
        <button class="fpm-btn fpm-btn--primary" :disabled="submitting" @click="submitLocation">提交纠错</button>
      </div>
    </div>

    <div v-if="toast" class="fpm-toast">{{ toast }}</div>
  </div>
</template>

<script setup>
import { onMounted, onUnmounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { resolveApiBase } from "../api/serverConfig.js";

import Map from "ol/Map";
import View from "ol/View";
import GeoJSON from "ol/format/GeoJSON";
import TileLayer from "ol/layer/Tile";
import XYZ from "ol/source/XYZ";
import VectorLayer from "ol/layer/Vector";
import VectorSource from "ol/source/Vector";
import Stroke from "ol/style/Stroke";
import Fill from "ol/style/Fill";
import Style from "ol/style/Style";
import Text from "ol/style/Text";
import Draw from "ol/interaction/Draw";

/**
 * 农户门户·地块位置页（/p/map/:parcelUid，免登录但需农户会话令牌）。
 * - 数据：GET /api/v1/public/farmer/parcel-geom —— 后端已做"本户地块"归属校验；
 * - 坐标：后端下发 EPSG:4490（CGCS2000 经纬度）GeoJSON，前端按 4326 读入、
 *   投到 3857 与天地图影像底图叠加渲染；
 * - 位置纠错：参考 App 新增地块的绘制方式（ol/interaction/Draw 多边形），
 *   农户重绘正确位置 → 作为特殊纠错项 __parcel_location__ 提交（GeoJSON），
 *   只留痕不改库，调查员在承包方弹窗里看到后手工修正图形。
 */

const TOKEN_KEY = "farmer_portal_token";
const TOKEN_TS_KEY = "farmer_portal_token_ts";
const SESSION_MS = 30 * 60 * 1000;

// 与主应用 config/mapLayers.js 同一 tk（天地图开发者通用 key）
const TIANDITU_TK = "d9d9f17f6979a9b6cc681e5b1589f750";

const route = useRoute();
const router = useRouter();
const mapEl = ref(null);
const info = ref({});
const error = ref("");
const toast = ref("");
const drawing = ref(false);
const drawnFeature = ref(false);
const sketchCount = ref(0);
const reason = ref("");
const submitting = ref(false);
const locationPending = ref(false);
const historyStatus = ref("");

let map = null;
let parcelSource = null;
let draftSource = null;
let historySource = null;
let drawInteraction = null;
let toastTimer = null;

function showToast(msg) {
  toast.value = msg;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (toast.value = ""), 3000);
}

function goBack() {
  router.back();
}

onMounted(async () => {
  const token = sessionStorage.getItem(TOKEN_KEY);
  const ts = Number(sessionStorage.getItem(TOKEN_TS_KEY) || 0);
  if (!token || Date.now() - ts >= SESSION_MS) {
    router.replace("/p");
    return;
  }
  try {
    const resp = await fetch(
      `${resolveApiBase()}/public/farmer/parcel-geom?parcelUid=${encodeURIComponent(route.params.parcelUid)}`,
      { headers: { "X-Farmer-Token": token } },
    );
    let body = null;
    try {
      body = await resp.json();
    } catch {
      body = null;
    }
    if (!resp.ok) throw new Error(body?.detail || "地块图形加载失败");
    info.value = body.data;
    renderMap(body.data.geojson);
    loadMyLocationCorrections(token);
  } catch (err) {
    error.value = err.message || "地块图形加载失败";
  }
});

async function loadMyLocationCorrections(token) {
  // 已有待处理的位置纠错时隐藏重绘入口（后端提交也会 409 拦）；
  // 历史绘制（含已采纳/已驳回）回显在地图上，让农户能看到当时画的。
  const STATUS = { pending: "待处理", accepted: "已采纳", rejected: "未采纳" };
  try {
    const resp = await fetch(`${resolveApiBase()}/public/farmer/my-corrections`, {
      headers: { "X-Farmer-Token": token },
    });
    const body = await resp.json();
    const rows = body?.data || [];
    const mine = rows.filter(
      (c) => c.fieldKey === "__parcel_location__" && c.targetUid === route.params.parcelUid,
    );
    locationPending.value = mine.some((c) => c.status === "pending");
    const latest = [...mine].sort((a, b) => b.id - a.id)[0];
    if (latest) {
      historyStatus.value = STATUS[latest.status] || latest.status;
      try {
        const geom = JSON.parse(latest.newValue);
        const feature = new GeoJSON().readFeature(geom, {
          dataProjection: "EPSG:4326",
          featureProjection: "EPSG:3857",
        });
        historySource?.addFeature(feature);
      } catch {
        /* 历史图形解析失败不影响主流程 */
      }
    }
  } catch {
    /* 忽略：提交时后端仍会拦 */
  }
}

function renderMap(geojson) {
  const format = new GeoJSON();
  const features = format.readFeatures(geojson, {
    dataProjection: "EPSG:4326",
    featureProjection: "EPSG:3857",
  });
  parcelSource = new VectorSource({ features });
  const label = info.value.dkmc || "";
  const parcelLayer = new VectorLayer({
    source: parcelSource,
    zIndex: 10,
    style: () =>
      new Style({
        stroke: new Stroke({ color: "#d64545", width: 3 }),
        fill: new Fill({ color: "rgba(214, 69, 69, 0.12)" }),
        text: label
          ? new Text({
              text: label,
              font: "13px system-ui, sans-serif",
              fill: new Fill({ color: "#7a2e2e" }),
              stroke: new Stroke({ color: "#fff", width: 3 }),
              overflow: true,
            })
          : undefined,
      }),
  });

  // 农户重绘草稿层（蓝色，区别于登记边界的红色）
  draftSource = new VectorSource();
  const draftLayer = new VectorLayer({
    source: draftSource,
    zIndex: 20,
    style: new Style({
      stroke: new Stroke({ color: "#1d72d2", width: 3 }),
      fill: new Fill({ color: "rgba(29, 114, 210, 0.18)" }),
    }),
  });

  // 历史绘制回显层：曾提交过的位置纠错（虚线回显）
  historySource = new VectorSource();
  const historyLayer = new VectorLayer({
    source: historySource,
    zIndex: 15,
    style: new Style({
      stroke: new Stroke({ color: "#1d72d2", width: 2.5, lineDash: [10, 7] }),
      fill: new Fill({ color: "rgba(29, 114, 210, 0.06)" }),
    }),
  });

  map = new Map({
    target: mapEl.value,
    layers: [
      // 天地图影像 + 注记（与主应用同一 key，3857）
      new TileLayer({
        source: new XYZ({
          url: `https://t6.tianditu.gov.cn/DataServer?T=img_w&x={x}&y={y}&l={z}&tk=${TIANDITU_TK}`,
          crossOrigin: "anonymous",
          maxZoom: 18,
        }),
      }),
      new TileLayer({
        source: new XYZ({
          url: `https://t6.tianditu.gov.cn/DataServer?T=cia_w&x={x}&y={y}&l={z}&tk=${TIANDITU_TK}`,
          crossOrigin: "anonymous",
          maxZoom: 18,
        }),
      }),
      parcelLayer,
      historyLayer,
      draftLayer,
    ],
    view: new View({
      projection: "EPSG:3857",
      center: [0, 0],
      zoom: 1,
    }),
  });
  const size = map.getSize() || [600, 400];
  map.getView().fit(parcelSource.getExtent(), { size, padding: [48, 48, 48, 48], maxZoom: 18 });
}

// ---------------------------------------------------------------------------
// 位置纠错：绘制 → 抽屉提交（参考 App 新增地块的 Draw 多边形交互）
// ---------------------------------------------------------------------------

function startDraw() {
  if (!map || drawing.value) return;
  drawing.value = true;
  sketchCount.value = 0;
  drawInteraction = new Draw({
    source: draftSource,
    type: "Polygon",
    style: new Style({
      stroke: new Stroke({ color: "#1d72d2", width: 3, lineDash: [8, 6] }),
      fill: new Fill({ color: "rgba(29, 114, 210, 0.12)" }),
    }),
  });
  drawInteraction.on("drawend", onDrawEnd);
  map.addInteraction(drawInteraction);
}

// 参考 App 新增地块：以屏幕正中心为笔尖，拖动地图选点
function addCenterPoint() {
  if (!map || !drawInteraction) return;
  const center = map.getView().getCenter();
  drawInteraction.appendCoordinates([center]);
  sketchCount.value += 1;
}

function undoPoint() {
  if (!drawInteraction) return;
  if (sketchCount.value <= 0) {
    cancelDraw();
    return;
  }
  drawInteraction.removeLastPoint();
  sketchCount.value -= 1;
}

function finishDraw() {
  if (!drawInteraction || !map) return;
  if (sketchCount.value < 3) {
    showToast("至少画 3 个点才能围成地块");
    return;
  }
  drawInteraction.finishDrawing();
}

function onDrawEnd(event) {
  drawing.value = false;
  if (drawInteraction) {
    map.removeInteraction(drawInteraction);
    drawInteraction = null;
  }
  drawnFeature.value = true;
}

function cancelDraw() {
  drawing.value = false;
  sketchCount.value = 0;
  if (drawInteraction && map) {
    map.removeInteraction(drawInteraction);
    drawInteraction = null;
  }
  draftSource?.clear();
  drawnFeature.value = false;
  reason.value = "";
}

function clearDrawn() {
  // 抽屉里"重新画"：清掉草稿，回到浏览态，由用户再次点按钮进入绘制
  draftSource?.clear();
  drawnFeature.value = false;
  reason.value = "";
}

async function submitLocation() {
  if (!reason.value.trim()) {
    showToast("请填写纠错理由");
    return;
  }
  const feature = draftSource?.getFeatures()[0];
  if (!feature) {
    showToast("请先画出新的位置");
    return;
  }
  const geojson = new GeoJSON();
  const geometry = geojson.writeFeatureObject(feature, {
    featureProjection: "EPSG:3857",
    dataProjection: "EPSG:4326",
  }).geometry;
  submitting.value = true;
  try {
    const form = new FormData();
    form.append(
      "payload",
      JSON.stringify([
        {
          targetTable: "survey_dk_result",
          targetUid: route.params.parcelUid,
          fieldKey: "__parcel_location__",
          newValue: JSON.stringify(geometry),
          reason: reason.value.trim(),
        },
      ]),
    );
    const resp = await fetch(`${resolveApiBase()}/public/farmer/corrections`, {
      method: "POST",
      headers: { "X-Farmer-Token": sessionStorage.getItem(TOKEN_KEY) || "" },
      body: form,
    });
    let body = null;
    try {
      body = await resp.json();
    } catch {
      body = null;
    }
    if (!resp.ok) throw new Error(body?.detail || "提交失败，请稍后再试");
    locationPending.value = true;
    cancelDraw();
    showToast("已提交，调查员会尽快核实处理");
  } catch (err) {
    showToast(err.message || "提交失败，请稍后再试");
  } finally {
    submitting.value = false;
  }
}

onUnmounted(() => {
  clearTimeout(toastTimer);
  map?.setTarget(null);
  map = null;
  historySource = null;
});
</script>

<style scoped>
.fpm-page {
  max-width: 520px;
  margin: 0 auto;
  font-family: system-ui, -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;
  color: #26302a;
  background: #1c2620;
  height: 100vh;
  display: flex;
  flex-direction: column;
  box-sizing: border-box;
}
.fpm-header {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 14px;
  background: #f2f5f0;
  border-radius: 0 0 14px 14px;
  z-index: 6;
  flex-shrink: 0;
}
.fpm-back {
  border: 1px solid #cfe6db;
  background: #fff;
  color: #0f6e56;
  border-radius: 18px;
  padding: 6px 14px;
  font-size: 13px;
  cursor: pointer;
  flex-shrink: 0;
}
.fpm-title {
  min-width: 0;
}
.fpm-title__name {
  font-size: 16px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.fpm-title__meta {
  font-size: 12px;
  color: #7a8a7e;
  margin-top: 2px;
}
.fpm-map-wrap {
  flex: 1;
  position: relative;
  min-height: 0;
}
.fpm-map {
  width: 100%;
  height: 100%;
  background: #dfe6dd;
}
.fpm-history-chip {
  position: absolute;
  top: 10px;
  left: 10px;
  background: rgba(255, 255, 255, 0.92);
  color: #1d5d8f;
  font-size: 12px;
  border-radius: 14px;
  padding: 6px 12px;
  z-index: 5;
  max-width: 82%;
}
.fpm-load-error {
  position: absolute;
  top: 40%;
  left: 50%;
  transform: translate(-50%, -50%);
  background: rgba(255, 255, 255, 0.95);
  color: #a32d2d;
  font-size: 14px;
  border-radius: 12px;
  padding: 14px 18px;
  z-index: 8;
  text-align: center;
  max-width: 80%;
}
/* 缩放按钮挪到右下（参考 App 布局） */
.fpm-map-wrap :deep(.ol-zoom) {
  top: auto;
  left: auto;
  right: 12px;
  bottom: 110px;
}
.fpm-crosshair {
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  pointer-events: none;
  z-index: 5;
}
.fpm-toolbar {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 28px;
  display: flex;
  justify-content: center;
  gap: 28px;
  z-index: 5;
}
.fpm-tool {
  width: 56px;
  height: 56px;
  border-radius: 50%;
  border: none;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  box-shadow: 0 2px 10px rgba(0, 0, 0, 0.35);
}
.fpm-tool--undo {
  background: #2f80ed;
}
.fpm-tool--point {
  background: #f2994a;
}
.fpm-tool--done {
  background: #27ae60;
}
.fpm-tool--done:disabled {
  background: #9dbcae;
  cursor: not-allowed;
}
.fpm-actions {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 28px;
  display: flex;
  justify-content: center;
  pointer-events: none;
  z-index: 5;
}
.fpm-act-btn {
  pointer-events: auto;
  border: none;
  background: #0f6e56;
  color: #fff;
  border-radius: 20px;
  padding: 10px 18px;
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
  box-shadow: 0 2px 8px rgba(15, 110, 86, 0.35);
}
.fpm-act-btn:disabled {
  background: #9db8ae;
  cursor: not-allowed;
}
.fpm-act-btn--warn {
  background: #b45f2c;
}
.fpm-edit {
  position: fixed;
  left: 0;
  right: 0;
  bottom: 0;
  max-width: 520px;
  margin: 0 auto;
  background: #fff;
  border-radius: 18px 18px 0 0;
  box-shadow: 0 -4px 18px rgba(20, 45, 33, 0.18);
  padding: 14px 16px 20px;
  z-index: 20;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.fpm-edit__bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.fpm-edit__title {
  font-size: 15px;
  font-weight: 700;
}
.fpm-edit__close {
  border: none;
  background: none;
  font-size: 18px;
  color: #5d6f64;
  cursor: pointer;
  padding: 4px;
}
.fpm-edit__old {
  font-size: 13px;
  color: #43554b;
  background: #eef5f1;
  border-radius: 8px;
  padding: 8px 10px;
}
.fpm-textarea {
  border: 1px solid #cfe0d6;
  border-radius: 10px;
  padding: 10px 12px;
  font-size: 14px;
  min-height: 72px;
  resize: vertical;
  font-family: inherit;
  box-sizing: border-box;
}
.fpm-btn-row {
  display: flex;
  gap: 10px;
}
.fpm-btn {
  flex: 1;
  border-radius: 22px;
  padding: 12px 0;
  font-size: 15px;
  font-weight: 600;
  cursor: pointer;
  border: 1px solid transparent;
}
.fpm-btn--ghost {
  background: #fff;
  border-color: #b9d4c8;
  color: #0f6e56;
}
.fpm-btn--primary {
  background: #0f6e56;
  color: #fff;
}
.fpm-btn--primary:disabled {
  opacity: 0.6;
}
.fpm-toast {
  position: fixed;
  left: 50%;
  bottom: 96px;
  transform: translateX(-50%);
  background: rgba(23, 43, 35, 0.9);
  color: #fff;
  font-size: 13px;
  border-radius: 18px;
  padding: 10px 18px;
  z-index: 30;
  max-width: 80vw;
  text-align: center;
}
</style>
