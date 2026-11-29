<template>
  <!-- 农户位置纠错对比：登记边界（红线）vs 农户重绘（橙虚线）。
       几何来源：登记 = 地块列表行的 geometry（EPSG:4326 GeoJSON）；
       农户重绘 = farmer_corrections.newValue（农户门户地图画的 GeoJSON Polygon）。 -->
  <el-dialog
    :model-value="visible"
    :title="dialogTitle"
    width="72vw"
    top="4vh"
    append-to-body
    destroy-on-close
    @update:model-value="emit('update:visible', $event)"
    @opened="initMap"
    @closed="cleanup"
  >
    <div ref="mapEl" class="fld-map"></div>
    <div class="fld-legend">
      <span class="fld-legend__item"><i class="fld-swatch fld-swatch--reg"></i>登记边界</span>
      <span class="fld-legend__item"><i class="fld-swatch fld-swatch--drawn"></i>农户重绘位置</span>
    </div>
    <div v-for="c in corrections" :key="c.id" class="fld-item">
      <div v-if="c.reason" class="fld-item__reason">农户说明：{{ c.reason }}</div>
      <div class="fld-item__meta">提交时间：{{ formatTime(c.createdAt) }}</div>
    </div>
    <template #footer>
      <el-button type="primary" plain :disabled="!corrections.length" @click="emit('resolve', { action: 'accept', items: corrections })">
        已手工处理
      </el-button>
      <el-button plain :disabled="!corrections.length" @click="emit('resolve', { action: 'reject', items: corrections })">
        不改了
      </el-button>
      <el-button @click="emit('update:visible', false)">关闭</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { nextTick, ref, computed } from "vue";
import Map from "ol/Map";
import View from "ol/View";
import TileLayer from "ol/layer/Tile";
import VectorLayer from "ol/layer/Vector";
import VectorSource from "ol/source/Vector";
import XYZ from "ol/source/XYZ";
import GeoJSON from "ol/format/GeoJSON";
import Style from "ol/style/Style";
import Stroke from "ol/style/Stroke";
import Fill from "ol/style/Fill";

// 与主应用 config/mapLayers.js 同一 tk（天地图开发者通用 key）
const TIANDITU_TK = "d9d9f17f6979a9b6cc681e5b1589f750";

const props = defineProps({
  visible: { type: Boolean, default: false },
  // { dkbm, dkmc, geometry(登记 GeoJSON 4326), corrections(位置纠错列表) }
  context: { type: Object, default: null },
});

const emit = defineEmits(["update:visible", "resolve"]);

const mapEl = ref(null);
let map = null;

const corrections = computed(() => props.context?.corrections || []);
const dialogTitle = computed(() =>
  `农户位置纠错对比 - ${props.context?.dkbm || ""}${props.context?.dkmc ? "（" + props.context.dkmc + "）" : ""}`,
);

function formatTime(value) {
  if (!value) return "-";
  return String(value).replace("T", " ").slice(0, 16);
}

function initMap() {
  nextTick(() => {
    if (!mapEl.value) return;
    map = new Map({
      target: mapEl.value,
      view: new View({ center: [0, 0], zoom: 3 }),
      layers: [
        new TileLayer({ source: new XYZ({ url: `https://t6.tianditu.gov.cn/DataServer?T=img_w&x={x}&y={y}&l={z}&tk=${TIANDITU_TK}`, maxZoom: 18, attributions: "" }) }),
        new TileLayer({ source: new XYZ({ url: `https://t6.tianditu.gov.cn/DataServer?T=cia_w&x={x}&y={y}&l={z}&tk=${TIANDITU_TK}`, maxZoom: 18, attributions: "" }) }),
      ],
    });

    const format = new GeoJSON();
    const regSource = new VectorSource();
    const drawnSource = new VectorSource();

    const regGeom = props.context?.geometry;
    if (regGeom) {
      try {
        regSource.addFeature(format.readFeature(regGeom, { dataProjection: "EPSG:4326", featureProjection: "EPSG:3857" }));
      } catch {
        /* 登记图形解析失败不阻断农户图形展示 */
      }
    }
    for (const c of corrections.value) {
      try {
        const geom = JSON.parse(c.newValue);
        drawnSource.addFeature(format.readFeature(geom, { dataProjection: "EPSG:4326", featureProjection: "EPSG:3857" }));
      } catch {
        /* 农户图形异常跳过 */
      }
    }

    map.addLayer(
      new VectorLayer({
        source: regSource,
        zIndex: 10,
        style: new Style({
          stroke: new Stroke({ color: "#d63031", width: 2.5 }),
          fill: new Fill({ color: "rgba(214, 48, 49, 0.08)" }),
        }),
      }),
    );
    map.addLayer(
      new VectorLayer({
        source: drawnSource,
        zIndex: 20,
        style: new Style({
          stroke: new Stroke({ color: "#f2994a", width: 3, lineDash: [10, 7] }),
          fill: new Fill({ color: "rgba(242, 153, 74, 0.18)" }),
        }),
      }),
    );

    // 两类图形外包框取并集后缩放定位；单边缺失时用另一边
    const re = regSource.getExtent();
    const de = drawnSource.getExtent();
    const finite = (e) => e.every((v) => Number.isFinite(v));
    let combined = null;
    if (finite(re) && finite(de)) {
      combined = [Math.min(re[0], de[0]), Math.min(re[1], de[1]), Math.max(re[2], de[2]), Math.max(re[3], de[3])];
    } else if (finite(re)) {
      combined = re;
    } else if (finite(de)) {
      combined = de;
    }
    if (combined) {
      map.getView().fit(combined, { padding: [40, 40, 40, 40], maxZoom: 17 });
    }
  });
}

function cleanup() {
  map?.setTarget(null);
  map = null;
}
</script>

<style scoped>
.fld-map {
  width: 100%;
  height: 52vh;
  min-height: 320px;
  border: 1px solid #dcdfe6;
  border-radius: 6px;
  background: #dfe6dd;
}
.fld-legend {
  display: flex;
  gap: 18px;
  margin-top: 8px;
  font-size: 12px;
  color: #606266;
}
.fld-legend__item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.fld-swatch {
  display: inline-block;
  width: 26px;
  height: 0;
  border-top: 3px solid #d63031;
}
.fld-swatch--drawn {
  border-top: 3px dashed #f2994a;
}
.fld-item {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed #ebeef5;
  font-size: 13px;
  color: #606266;
}
.fld-item__reason {
  color: #303133;
}
.fld-item__meta {
  margin-top: 2px;
  font-size: 12px;
  color: #909399;
}
</style>
