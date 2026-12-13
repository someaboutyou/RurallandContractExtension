<template>
  <el-dialog
    append-to-body
    v-model="visible"
    title="批量创建地块（大地块分割）"
    width="96%"
    top="2vh"
    destroy-on-close
    class="batch-split-dialog"
    @opened="handleDialogOpened"
    @closed="handleDialogClosed"
  >
    <el-alert
      title="操作流程：上传/绘制大地块 → 上传农户 Excel 或添加承包户并填写分配面积 → 选一条边或绘制方向线 → 分割预览 → 确认。要求：大地块为单个简单多边形、不与已有地块压盖、Σ分配面积与大地块实测面积误差不超过 0.01㎡（可用「一键补差」把差值补到最后一户）。"
      type="info"
      :closable="false"
      show-icon
      class="bs-alert"
    />

    <div class="bs-toolbar">
      <label class="bs-upload-btn">
        <input class="bs-upload-input" type="file" accept=".zip,application/zip" @change="handleBigParcelShp" />
        <span>上传大地块 SHP</span>
      </label>
      <el-button
        size="small"
        :type="drawMode === 'parcel' ? 'primary' : 'default'"
        @click="startDrawBigParcel"
      >
        绘制大地块
      </el-button>
      <span class="bs-toolbar-sep">大地块：{{ bigParcelLabel }}</span>
      <el-divider direction="vertical" />
      <el-button
        size="small"
        :type="pickEdgeMode ? 'primary' : 'default'"
        :disabled="!bigParcelGeometry"
        @click="startPickEdge"
      >
        选切割边
      </el-button>
      <el-button
        size="small"
        :type="drawMode === 'line' ? 'primary' : 'default'"
        :disabled="!bigParcelGeometry"
        @click="startDrawDirectionLine"
      >
        绘方向线
      </el-button>
      <el-button size="small" :disabled="!direction" @click="clearDirection">清除方向</el-button>
      <span class="bs-toolbar-sep">方向：{{ directionLabel }}</span>
      <el-divider direction="vertical" />
      <el-button size="small" type="primary" plain :loading="previewing" :disabled="!canPreview" @click="handlePreview">
        分割预览
      </el-button>
      <span class="bs-flex"></span>
      <label class="bs-upload-btn">
        <input class="bs-upload-input" type="file" accept=".xls" @change="handleAllocationXls" />
        <span>上传农户 Excel(.xls)</span>
      </label>
      <el-button size="small" @click="openPicker(null)">添加承包户</el-button>
      <el-button size="small" plain type="danger" :disabled="!allocations.length" @click="clearAllocations">
        清空列表
      </el-button>
    </div>

    <div class="bs-body">
      <div class="bs-map-card">
        <div class="bs-map-toolbar">
          <span>地图：影像底图 + 已有地块（绿色图层）+ 大地块 + 预览分块</span>
          <span class="bs-flex"></span>
          <el-select v-model="activeBasemap" size="small" placeholder="底图" class="bs-basemap-select" @change="switchBasemap">
            <el-option
              v-for="opt in basemapOptions"
              :key="opt.value"
              :label="opt.label"
              :value="opt.value"
            />
          </el-select>
        </div>
        <div ref="mapRoot" class="bs-map"></div>
        <div class="bs-map-status">
          <span v-if="preview">
            大地块实测：{{ preview.bigParcelAreaMu }} 亩 |
            Σ分配：{{ preview.allocatedAreaMu }} 亩 |
            差值：{{ formatDiff(preview.diffSqm) }} ㎡
          </span>
          <span v-else>完成大地块、农户列表与切割方向后，点击「分割预览」。</span>
          <span v-if="preview?.overlaps?.length" class="bs-status-danger">
            压盖：{{ preview.overlaps.map((item) => item.dkbm).join("、") }}
          </span>
          <span v-else-if="preview" class="bs-status-ok">无压盖</span>
        </div>
      </div>

      <div class="bs-side">
        <div class="bs-side-header">
          <span>农户分配列表（{{ allocations.length }} 户，列表顺序 = 切割顺序）</span>
          <span class="bs-flex"></span>
          <el-button size="small" :disabled="!canBalance" @click="handleBalance">一键补差到末行</el-button>
        </div>
        <el-table :data="allocations" size="small" border height="100%" class="bs-table" row-key="key">
          <el-table-column type="index" label="#" width="44" align="center" />
          <el-table-column label="承包户" min-width="130">
            <template #default="{ row }">
              <div class="bs-name-cell">
                <span :class="{ 'bs-name-missing': !row.contractorUid }">{{ row.name || "未选择承包户" }}</span>
                <el-tag v-if="row.contractorUid" size="small" type="success">已挂接</el-tag>
                <el-tag v-else size="small" type="danger">未匹配</el-tag>
              </div>
              <div v-if="row.candidates?.length" class="bs-candidates">
                Excel 命中 {{ row.candidates.length }} 户同名，请点「选择」指认
              </div>
            </template>
          </el-table-column>
          <el-table-column label="地块名称" min-width="140">
            <template #default="{ row, $index }">
              <el-input
                v-model="row.dkmc"
                size="small"
                clearable
                :placeholder="defaultParcelName($index)"
                @change="clearPreview"
              />
            </template>
          </el-table-column>
          <el-table-column label="分配面积(亩)" width="125">
            <template #default="{ row }">
              <el-input-number
                v-model="row.areaMu"
                size="small"
                :min="0"
                :max="9999999"
                :precision="4"
                :step="0.1"
                :controls="false"
                style="width: 105px"
              />
            </template>
          </el-table-column>
          <el-table-column label="预览(亩)" width="82" align="right">
            <template #default="{ row }">
              <span v-if="row.partAreaMu !== null">{{ row.partAreaMu }}</span>
              <span v-else>-</span>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="185" align="center">
            <template #default="{ row, $index }">
              <el-button link size="small" type="primary" @click="openPicker($index)">选择</el-button>
              <el-button link size="small" :disabled="$index === 0" @click="moveRow($index, -1)">上移</el-button>
              <el-button
                link
                size="small"
                :disabled="$index === allocations.length - 1"
                @click="moveRow($index, 1)"
              >
                下移
              </el-button>
              <el-button link size="small" type="danger" @click="removeRow($index)">删除</el-button>
            </template>
          </el-table-column>
        </el-table>
        <div class="bs-summary">
          <div class="bs-summary-row">
            <span>Σ 分配面积</span>
            <b>{{ totalAreaMu }} 亩</b>
          </div>
          <div class="bs-summary-row" v-if="preview">
            <span>与大地块差值</span>
            <span :class="preview.areaWithinTolerance ? 'bs-status-ok' : 'bs-status-danger'">
              {{ formatDiff(preview.diffSqm) }} ㎡（允许 ±0.01）
            </span>
          </div>
          <div class="bs-summary-row" v-if="preview">
            <span>逐块最大偏差</span>
            <span>{{ maxDeviationSqm }} ㎡</span>
          </div>
        </div>
      </div>
    </div>

    <template #footer>
      <el-button @click="visible = false">取消</el-button>
      <el-button type="primary" :loading="submitting" :disabled="!canSubmit" @click="handleSubmit">
        确认分割并挂接{{ allocations.length ? `（${allocations.length} 户）` : "" }}
      </el-button>
    </template>

    <!-- 承包户选择器：服务端关键字搜索（大批次不全量拉取） -->
    <el-dialog
      v-model="pickerVisible"
      :title="pickerTargetIndex === null ? '添加承包户' : '指认承包户'"
      width="680px"
      append-to-body
    >
      <div class="bs-picker-bar">
        <el-input
          v-model="pickerKeyword"
          clearable
          placeholder="搜索承包方名称 / 编码"
          style="width: 260px"
          @keyup.enter="searchPicker"
          @clear="searchPicker"
        />
        <el-button @click="searchPicker">查询</el-button>
        <span class="bs-flex"></span>
        <span class="bs-picker-total">共 {{ pickerTotal }} 户</span>
      </div>
      <el-table :data="pickerRows" size="small" border height="320" v-loading="pickerLoading">
        <el-table-column prop="cbfmc" label="承包方名称" min-width="140" />
        <el-table-column prop="cbfbm" label="承包方编码" min-width="170" show-overflow-tooltip />
        <el-table-column prop="householdNo" label="户号" width="110" />
        <el-table-column label="操作" width="80" align="center">
          <template #default="{ row }">
            <el-button link size="small" type="primary" @click="handlePickContractor(row)">选择</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination
        :current-page="pickerPage"
        :page-size="pickerPageSize"
        :total="pickerTotal"
        background
        layout="prev, pager, next"
        class="bs-picker-pagination"
        @current-change="handlePickerPage"
      />
    </el-dialog>

    <!-- 提交成功后的创建结果：可逐块进入界址点 / 界址线维护 -->
    <el-dialog
      v-model="createdVisible"
      title="批量创建完成"
      width="760px"
      append-to-body
      :close-on-click-modal="false"
    >
      <el-alert
        title="地块已创建并挂接到承包户。如需调整地块的界址点 / 界址线属性，请点对应行的「界址维护」。"
        type="success"
        :closable="false"
        show-icon
        class="bs-alert"
      />
      <el-table :data="createdRows" size="small" border max-height="380">
        <el-table-column type="index" label="#" width="44" align="center" />
        <el-table-column prop="dkbm" label="地块编码" min-width="170" show-overflow-tooltip />
        <el-table-column prop="dkmc" label="地块名称" min-width="130" show-overflow-tooltip />
        <el-table-column prop="cbfmc" label="承包户" min-width="110" show-overflow-tooltip />
        <el-table-column prop="scmj" label="面积(㎡)" width="100" align="right" />
        <el-table-column label="操作" width="100" align="center">
          <template #default="{ row }">
            <el-button link size="small" type="primary" @click="openBoundary(row)">界址维护</el-button>
          </template>
        </el-table-column>
      </el-table>
      <template #footer>
        <el-button @click="closeCreated">关闭</el-button>
      </template>
    </el-dialog>

    <BoundaryMaintainDialog ref="boundaryDialogRef" :can-manage="canManage" />
  </el-dialog>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, ref } from "vue";
import { ElMessage } from "element-plus";
import shp from "shpjs";
import Draw from "ol/interaction/Draw";
import GeoJSON from "ol/format/GeoJSON";
import Feature from "ol/Feature";
import { LineString } from "ol/geom";
import { fromLonLat } from "ol/proj";
import VectorLayer from "ol/layer/Vector";
import VectorSource from "ol/source/Vector";
import { Fill, Stroke, Style } from "ol/style";

import {
  commitBatchSplitParcels,
  fetchNearbySurveyParcels,
  fetchSurveyTasks,
  previewBatchAllocationXls,
  previewBatchSplitParcels,
} from "../../api/survey";
import { useDialogMap } from "../../composables/useDialogMap";
import BoundaryMaintainDialog from "./BoundaryMaintainDialog.vue";

const props = defineProps({
  batchId: { type: Number, default: null },
  canManage: { type: Boolean, default: false },
});

const emit = defineEmits(["done"]);

// 预览分块着色板：与分块序号一一对应（超过 10 户循环使用）。
const PART_COLORS = [
  "#2563eb", "#f59e0b", "#16a34a", "#dc2626", "#7c3aed",
  "#0891b2", "#65a30d", "#ea580c", "#db2777", "#475569",
];
const AREA_TOLERANCE_SQM = 0.01;

const visible = ref(false);
const previewing = ref(false);
const submitting = ref(false);

const bigParcelGeometry = ref(null);
const bigParcelName = ref("");
const bigParcelSourceFile = ref("");
const bigParcel3857Ring = ref([]);
const direction = ref(null);

const allocations = ref([]);
const preview = ref(null);
const previewRows = ref([]);

const drawMode = ref("");
const pickEdgeMode = ref(false);

let allocationKeySeed = 0;

const mapRoot = ref(null);
const {
  mapRef,
  mapReady,
  activeBasemap,
  basemapOptions,
  initMap,
  loadParcels,
  fitToParcels,
  switchBasemap,
  updateMapSize,
  destroyMap,
} = useDialogMap(mapRoot);

const geoJsonFormat = new GeoJSON();

const bigSource = new VectorSource();
const edgeSource = new VectorSource();
const dirSource = new VectorSource();
const previewSource = new VectorSource();
let draftLayersMounted = false;
let draftLayers = [];
let drawInteraction = null;
let clickKey = null;

const bigLayer = new VectorLayer({
  source: bigSource,
  style: new Style({
    fill: new Fill({ color: "rgba(37, 99, 235, 0.15)" }),
    stroke: new Stroke({ color: "#2563eb", width: 3, lineDash: [10, 6] }),
  }),
  zIndex: 1100,
});
const edgeLayer = new VectorLayer({
  source: edgeSource,
  style: new Style({ stroke: new Stroke({ color: "#f97316", width: 5 }) }),
  zIndex: 1110,
});
const dirLayer = new VectorLayer({
  source: dirSource,
  style: new Style({ stroke: new Stroke({ color: "#f97316", width: 3, lineDash: [8, 5] }) }),
  zIndex: 1115,
});
const previewLayer = new VectorLayer({
  source: previewSource,
  zIndex: 1090,
});

// ── 计算属性 ─────────────────────────────────────────────

const bigParcelLabel = computed(() => {
  if (!bigParcelGeometry.value) return "未提供";
  const from = bigParcelSourceFile.value ? `SHP ${bigParcelSourceFile.value}` : "地图绘制";
  return `${from}（${bigParcelName.value || "未命名"}）`;
});

const directionLabel = computed(() => {
  if (!direction.value) return "未选择";
  if (direction.value.type === "edge") return `大地块第 ${direction.value.edgeIndex + 1} 条边`;
  return "绘制的方向线";
});

const totalAreaMu = computed(() =>
  allocations.value.reduce((acc, row) => acc + (Number(row.areaMu) || 0), 0)
);

const maxDeviationSqm = computed(() => {
  const rows = preview.value?.parts || [];
  if (!rows.length) return "-";
  return Math.max(...rows.map((item) => Math.abs(Number(item.deviationSqm) || 0))).toFixed(4);
});

const canPreview = computed(() => Boolean(bigParcelGeometry.value && direction.value));

const canBalance = computed(() => {
  if (!preview.value || !allocations.value.length) return false;
  return Math.abs(Number(preview.value.diffSqm) || 0) > 0;
});

const canSubmit = computed(() => Boolean(preview.value?.valid && allocations.value.length));

// ── 地图图层/交互 ────────────────────────────────────────

function ensureDraftLayers() {
  if (!mapRef.value || draftLayersMounted) return;
  for (const layer of draftLayers) mapRef.value.addLayer(layer);
  draftLayersMounted = true;
}

function removeDraftLayers() {
  if (!mapRef.value || !draftLayersMounted) return;
  for (const layer of draftLayers) mapRef.value.removeLayer(layer);
  draftLayersMounted = false;
}

function stopDraw() {
  if (drawInteraction && mapRef.value) {
    mapRef.value.removeInteraction(drawInteraction);
  }
  drawInteraction = null;
  drawMode.value = "";
  pickEdgeMode.value = false;
  if (clickKey && mapRef.value) {
    mapRef.value.un("singleclick", clickKey);
    clickKey = null;
  }
}

function fitToSource(source) {
  if (!mapRef.value || source.getFeatures().length === 0) return;
  mapRef.value.getView().fit(source.getExtent(), {
    padding: [50, 50, 50, 50],
    duration: 250,
    maxZoom: 18,
  });
}

function writeGeometryObject(feature) {
  if (!feature) return null;
  return geoJsonFormat.writeGeometryObject(feature.getGeometry(), {
    featureProjection: "EPSG:3857",
    dataProjection: "EPSG:4326",
    decimals: 8,
  });
}

// ── 大地块载入 ───────────────────────────────────────────

function setBigParcel(geometry, source, name) {
  clearPreview();
  clearDirection();
  bigSource.clear();
  bigParcelGeometry.value = geometry;
  bigParcelSourceFile.value = source;
  bigParcelName.value = name || "";
  bigParcel3857Ring.value = [];
  if (geometry) {
    const feature = geoJsonFormat.readFeature(
      { type: "Feature", geometry, properties: {} },
      { dataProjection: "EPSG:4326", featureProjection: "EPSG:3857" },
    );
    bigSource.addFeature(feature);
    const ring = geometry.coordinates?.[0] || [];
    const points = ring.length > 1 && ring[0][0] === ring[ring.length - 1][0] && ring[0][1] === ring[ring.length - 1][1]
      ? ring.slice(0, -1)
      : ring;
    bigParcel3857Ring.value = points.map(([lng, lat]) => fromLonLat([lng, lat]));
    fitToSource(bigSource);
  }
}

function clearBigParcel() {
  setBigParcel(null, "", "");
}

function extractBigParcelPolygons(parsed) {
  const polygons = [];
  const visit = (candidate) => {
    if (!candidate) return;
    if (Array.isArray(candidate)) {
      candidate.forEach(visit);
      return;
    }
    if (candidate.type === "Feature") {
      visit(candidate.geometry);
      return;
    }
    if (candidate.type === "FeatureCollection") {
      (candidate.features || []).forEach((item) => visit(item.geometry));
      return;
    }
    if (candidate.type === "Polygon") polygons.push(candidate);
    else if (candidate.type === "MultiPolygon") {
      (candidate.coordinates || []).forEach((coords) =>
        polygons.push({ type: "Polygon", coordinates: coords })
      );
    }
  };
  visit(parsed);
  return polygons;
}

async function handleBigParcelShp(event) {
  const file = event.target.files?.[0];
  event.target.value = "";
  if (!file) return;
  try {
    const buffer = await file.arrayBuffer();
    const parsed = await shp(buffer);
    const polygons = extractBigParcelPolygons(parsed);
    if (polygons.length === 0) {
      ElMessage.error("上传文件中未识别到面要素");
      return;
    }
    if (polygons.length > 1) {
      ElMessage.error(`上传文件包含 ${polygons.length} 个面，大地块必须是单个 Polygon`);
      return;
    }
    const polygon = polygons[0];
    const invalidRing = checkRingSelfIntersection(polygon.coordinates?.[0] || []);
    if (invalidRing) {
      ElMessage.error("大地块外环存在自相交，请修改为简单多边形后重新上传");
      return;
    }
    stopDraw();
    const name = file.name.replace(/\.zip$/i, "").replace(/\.shp$/i, "");
    setBigParcel(polygon, file.name, name);
    ElMessage.success("大地块已载入");
  } catch (error) {
    ElMessage.error(error?.message || "SHP 解析失败");
  }
}

function startDrawBigParcel() {
  if (!mapRef.value) return;
  stopDraw();
  bigSource.clear();
  bigParcelGeometry.value = null;
  bigParcelSourceFile.value = "";
  bigParcelName.value = "";
  bigParcel3857Ring.value = [];
  drawMode.value = "parcel";
  drawInteraction = new Draw({ source: bigSource, type: "Polygon" });
  drawInteraction.on("drawend", (event) => {
    const geometry = writeGeometryObject(event.feature);
    if (!geometry || geometry.type !== "Polygon") {
      ElMessage.warning("大地块绘制无效，请重新绘制");
      bigSource.clear();
      stopDraw();
      return;
    }
    const invalidRing = checkRingSelfIntersection(geometry.coordinates?.[0] || []);
    if (invalidRing) {
      ElMessage.error("绘制的地块存在自相交，请重新绘制为简单多边形");
      bigSource.clear();
      stopDraw();
      return;
    }
    setBigParcel(geometry, "", "绘制地块");
    stopDraw();
  });
  mapRef.value.addInteraction(drawInteraction);
}

// ── 切割方向 ─────────────────────────────────────────────

function clearDirection() {
  direction.value = null;
  edgeSource.clear();
  dirSource.clear();
  if (pickEdgeMode.value) stopDraw();
}

function startPickEdge() {
  if (!mapRef.value || !bigParcelGeometry.value) return;
  stopDraw();
  pickEdgeMode.value = true;
  drawMode.value = "";
  clickKey = (event) => handleEdgePickClick(event);
  mapRef.value.on("singleclick", clickKey);
}

function handleEdgePickClick(event) {
  const map = mapRef.value;
  const ring = bigParcel3857Ring.value;
  if (!map || ring.length < 3) return;
  const clickPoint = event.coordinate;
  const tolerance = 12 * map.getView().getResolution();
  let best = { distance: Infinity, index: -1 };
  for (let i = 0; i < ring.length; i += 1) {
    const a = ring[i];
    const b = ring[(i + 1) % ring.length];
    const distance = pointSegmentDistance(clickPoint, a, b);
    if (distance < best.distance) {
      best = { distance, index: i };
    }
  }
  if (best.index < 0 || best.distance > tolerance) {
    ElMessage.warning("请点击大地块边线附近以选择切割边");
    return;
  }
  direction.value = { type: "edge", edgeIndex: best.index };
  edgeSource.clear();
  dirSource.clear();
  const a = ring[best.index];
  const b = ring[(best.index + 1) % ring.length];
  edgeSource.addFeature(
    new Feature(new LineString([a, b]))
  );
  stopDraw();
  ElMessage.success(`已选择第 ${best.index + 1} 条边作为切割方向（切割线将平行于该边）`);
}

function startDrawDirectionLine() {
  if (!mapRef.value || !bigParcelGeometry.value) return;
  stopDraw();
  drawMode.value = "line";
  drawInteraction = new Draw({ source: dirSource, type: "LineString" });
  drawInteraction.on("drawend", (event) => {
    const geometry = writeGeometryObject(event.feature);
    if (!geometry || geometry.type !== "LineString" || (geometry.coordinates?.length || 0) < 2) {
      ElMessage.warning("方向线无效，请重新绘制");
      dirSource.clear();
      stopDraw();
      return;
    }
    direction.value = { type: "line", coordinates: geometry.coordinates };
    edgeSource.clear();
    stopDraw();
    ElMessage.success("方向线已设置，切割线将平行于该线");
  });
  mapRef.value.addInteraction(drawInteraction);
}

// ── 农户分配列表 ─────────────────────────────────────────

function nextAllocationKey() {
  allocationKeySeed += 1;
  return `alloc-${allocationKeySeed}`;
}

function addAllocationRow(contractor, areaMu = 0) {
  allocations.value.push({
    key: nextAllocationKey(),
    contractorUid: contractor?.contractorUid || "",
    name: contractor?.cbfmc || contractor?.name || "",
    cbfbm: contractor?.cbfbm || "",
    candidates: contractor?.candidates || null,
    areaMu: Number(areaMu) || 0,
    dkmc: "",
    partAreaMu: null,
  });
}

/** 未填写地块名称时的缺省名（与后端生成规则一致：前缀+序号号）。 */
function defaultParcelName(index) {
  const prefix = bigParcelName.value ? bigParcelName.value.slice(0, 30) : "分割地块";
  return `${prefix}${index + 1}号`;
}

function moveRow(index, offset) {
  const target = index + offset;
  if (target < 0 || target >= allocations.value.length) return;
  const rows = allocations.value;
  [rows[index], rows[target]] = [rows[target], rows[index]];
}

function removeRow(index) {
  allocations.value.splice(index, 1);
  clearPreview();
}

function clearAllocations() {
  allocations.value = [];
  clearPreview();
}

function clearPreview() {
  preview.value = null;
  previewRows.value = [];
  previewSource.clear();
  for (const row of allocations.value) row.partAreaMu = null;
}

async function handleAllocationXls(event) {
  const file = event.target.files?.[0];
  event.target.value = "";
  if (!file) return;
  if (!/\.xls$/i.test(file.name)) {
    ElMessage.warning("请选择 .xls 文件（与承包户清单导出同格式）");
    return;
  }
  if (!props.batchId) {
    ElMessage.warning("请先选择调查批次");
    return;
  }
  previewing.value = true;
  try {
    const { data } = await previewBatchAllocationXls(props.batchId, file);
    const result = data.data || {};
    let appended = 0;
    for (const row of result.rows || []) {
      // 同一承包户允许出现多行，导入不做去重。
      addAllocationRow(
        {
          contractorUid: row.contractorUid || "",
          cbfmc: row.matched ? row.candidates?.[0]?.cbfmc || row.name : row.name,
          cbfbm: row.matched ? row.candidates?.[0]?.cbfbm : "",
          candidates: row.candidates?.length ? row.candidates : null,
        },
        row.areaMu,
      );
      appended += 1;
    }
    const warnings = (result.warnings || []).length;
    const unmatched = result.unmatchedCount || 0;
    const parts = [`已导入 ${appended} 行`];
    if (unmatched) parts.push(`未匹配 ${unmatched} 行（请点「选择」指认）`);
    if (warnings) parts.push(`无效 ${warnings} 行`);
    if (unmatched || warnings) {
      ElMessage.warning(parts.join("，"));
    } else {
      ElMessage.success(parts.join("，"));
    }
    clearPreview();
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || "Excel 解析失败");
  } finally {
    previewing.value = false;
  }
}

function handleBalance() {
  if (!preview.value || !allocations.value.length) return;
  const last = allocations.value[allocations.value.length - 1];
  last.areaMu = Number(((Number(last.areaMu) || 0) + Number(preview.value.diffMu)).toFixed(8));
  clearPreview();
  ElMessage.success("已把差值补到最后一行，请重新分割预览");
}

// ── 承包户选择器 ─────────────────────────────────────────

const pickerVisible = ref(false);
const pickerTargetIndex = ref(null);
const pickerKeyword = ref("");
const pickerRows = ref([]);
const pickerTotal = ref(0);
const pickerPage = ref(1);
const pickerPageSize = 20;
const pickerLoading = ref(false);

function openPicker(targetIndex) {
  if (!props.batchId) {
    ElMessage.warning("请先选择调查批次");
    return;
  }
  pickerTargetIndex.value = targetIndex;
  pickerKeyword.value = "";
  pickerRows.value = [];
  pickerTotal.value = 0;
  pickerPage.value = 1;
  pickerVisible.value = true;
  searchPicker();
}

async function searchPicker() {
  pickerPage.value = 1;
  await loadPickerRows();
}

async function handlePickerPage(page) {
  pickerPage.value = page;
  await loadPickerRows();
}

async function loadPickerRows() {
  if (!props.batchId) return;
  pickerLoading.value = true;
  try {
    const { data } = await fetchSurveyTasks(props.batchId, {
      page: pickerPage.value,
      page_size: pickerPageSize,
      keyword: pickerKeyword.value.trim() || undefined,
    });
    pickerRows.value = data.data?.items || [];
    pickerTotal.value = data.data?.total || 0;
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || "加载承包户失败");
  } finally {
    pickerLoading.value = false;
  }
}

function handlePickContractor(task) {
  const contractor = {
    contractorUid: task.contractorUid,
    cbfmc: task.cbfmc,
    cbfbm: task.cbfbm,
  };
  if (pickerTargetIndex.value === null) {
    // 同一承包户允许添加多行（一户可分得多块）。
    addAllocationRow(contractor);
  } else {
    const row = allocations.value[pickerTargetIndex.value];
    if (row) {
      row.contractorUid = contractor.contractorUid;
      row.name = contractor.cbfmc;
      row.cbfbm = contractor.cbfbm;
      row.candidates = null;
    }
  }
  clearPreview();
  pickerVisible.value = false;
}

// ── 预览 / 提交 ──────────────────────────────────────────

function buildPayload() {
  return {
    bigParcelGeometry: bigParcelGeometry.value,
    bigParcelGeometrySrid: 4326,
    bigParcelName: bigParcelName.value || undefined,
    direction: direction.value,
    allocations: allocations.value.map((row) => ({
      contractorUid: row.contractorUid,
      areaMu: Number(row.areaMu) || 0,
      dkmc: (row.dkmc || "").trim() || undefined,
    })),
    namePrefix: bigParcelName.value ? bigParcelName.value.slice(0, 30) : "分割地块",
  };
}

function validateBeforePreview() {
  if (!bigParcelGeometry.value) {
    ElMessage.warning("请先上传或绘制大地块");
    return false;
  }
  if (!direction.value) {
    ElMessage.warning("请先选择切割边或绘制方向线");
    return false;
  }
  if (!allocations.value.length) {
    ElMessage.warning("请先通过 Excel 导入或「添加承包户」建立分配列表");
    return false;
  }
  for (const row of allocations.value) {
    if (!row.contractorUid) {
      ElMessage.warning("列表中存在未指认承包户的行，请先点「选择」补全");
      return false;
    }
    if (!(Number(row.areaMu) > 0)) {
      ElMessage.warning(`承包户 ${row.name || "未命名"} 的分配面积必须大于 0`);
      return false;
    }
  }
  return true;
}

async function handlePreview() {
  if (!validateBeforePreview()) return;
  previewing.value = true;
  try {
    const { data } = await previewBatchSplitParcels(props.batchId, buildPayload());
    const result = data.data || {};
    preview.value = result;
    const partsByIndex = new Map(
      (result.parts || []).map((item) => [item.index - 1, item]),
    );
    allocations.value.forEach((row, index) => {
      const part = partsByIndex.get(index);
      row.partAreaMu = part ? part.partAreaMu : null;
    });
    drawPreviewParts(result.parts || []);
    if (!result.valid) {
      if (!result.areaWithinTolerance) {
        ElMessage.error(
          `Σ分配面积与大地块实测面积相差 ${formatDiff(result.diffSqm)} ㎡，超出 ±${AREA_TOLERANCE_SQM}㎡，可点「一键补差到末行」`,
        );
      } else if (result.overlaps?.length) {
        ElMessage.error(`大地块与已有地块压盖：${result.overlaps.map((item) => item.dkbm).join("、")}`);
      }
    } else {
      ElMessage.success("预览通过：无压盖，面积差在允许范围内");
    }
  } catch (error) {
    ElMessage.error(
      error.response?.data?.detail
      || (error instanceof Error ? `分割预览失败：${error.message}` : "分割预览失败"),
    );
  } finally {
    previewing.value = false;
  }
}

function drawPreviewParts(parts) {
  previewSource.clear();
  parts.forEach((part, index) => {
    const color = PART_COLORS[index % PART_COLORS.length];
    const feature = geoJsonFormat.readFeature(
      { type: "Feature", geometry: part.geometry, properties: {} },
      { dataProjection: "EPSG:4326", featureProjection: "EPSG:3857" },
    );
    feature.setStyle(
      new Style({
        fill: new Fill({ color: hexToRgba(color, 0.35) }),
        stroke: new Stroke({ color, width: 2 }),
        zIndex: index + 1,
      }),
    );
    previewSource.addFeature(feature);
  });
  fitToSource(previewSource);
}

async function handleSubmit() {
  if (!canSubmit.value) {
    ElMessage.warning("请先完成分割预览并确保校验通过");
    return;
  }
  submitting.value = true;
  try {
    const { data } = await commitBatchSplitParcels(props.batchId, buildPayload());
    const result = data.data || {};
    ElMessage.success(`已创建 ${result.createdCount || 0} 个地块并挂接到承包户`);
    createdRows.value = result.parcels || [];
    createdVisible.value = true;
    emit("done");
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || "批量创建地块失败");
  } finally {
    submitting.value = false;
  }
}

// ── 创建结果 / 界址维护 ──────────────────────────────────

const createdVisible = ref(false);
const createdRows = ref([]);
const boundaryDialogRef = ref(null);

function openBoundary(row) {
  boundaryDialogRef.value?.open({
    batchId: props.batchId,
    contractorUid: row.contractorUid,
    dkbm: row.dkbm,
  });
}

function closeCreated() {
  createdVisible.value = false;
  visible.value = false;
}

// ── 工具函数 ─────────────────────────────────────────────

function formatDiff(value) {
  const num = Number(value) || 0;
  return `${num >= 0 ? "" : "-"}${Math.abs(num).toFixed(2)}`;
}

function hexToRgba(hex, alpha) {
  const value = hex.replace("#", "");
  const r = parseInt(value.slice(0, 2), 16);
  const g = parseInt(value.slice(2, 4), 16);
  const b = parseInt(value.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

function pointSegmentDistance(point, a, b) {
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const lengthSq = dx * dx + dy * dy;
  if (lengthSq === 0) {
    return Math.hypot(point[0] - a[0], point[1] - a[1]);
  }
  let t = ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / lengthSq;
  t = Math.max(0, Math.min(1, t));
  const projX = a[0] + t * dx;
  const projY = a[1] + t * dy;
  return Math.hypot(point[0] - projX, point[1] - projY);
}

/** 简单多边形预检：外环相邻段以外的任何两段相交即判自相交。 */
function checkRingSelfIntersection(ring) {
  const points = ring.length > 1 && ring[0][0] === ring[ring.length - 1][0] && ring[0][1] === ring[ring.length - 1][1]
    ? ring.slice(0, -1)
    : ring;
  const n = points.length;
  if (n < 3) return true;
  const segmentsIntersect = (p1, p2, p3, p4) => {
    const orient = (a, b, c) => {
      const cross = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]);
      if (Math.abs(cross) < 1e-12) return 0;
      return cross > 0 ? 1 : -1;
    };
    const d1 = orient(p3, p4, p1);
    const d2 = orient(p3, p4, p2);
    const d3 = orient(p1, p2, p3);
    const d4 = orient(p1, p2, p4);
    if (d1 * d2 < 0 && d3 * d4 < 0) return true;
    return false;
  };
  for (let i = 0; i < n; i += 1) {
    for (let j = i + 2; j < n; j += 1) {
      if (i === 0 && j === n - 1) continue;
      if (
        segmentsIntersect(points[i], points[(i + 1) % n], points[j], points[(j + 1) % n])
      ) {
        return true;
      }
    }
  }
  return false;
}

// ── 生命周期 ─────────────────────────────────────────────

async function handleDialogOpened() {
  await nextTick();
  if (!mapReady.value) {
    await initMap();
  }
  draftLayers = [previewLayer, bigLayer, edgeLayer, dirLayer];
  ensureDraftLayers();
  await nextTick();
  updateMapSize();
  // 异步定位：缩放到当前批次第一个有地块的承包户（不阻塞弹窗打开）。
  zoomToFirstContractorParcel();
}

async function zoomToFirstContractorParcel() {
  if (!props.batchId) return;
  try {
    const { data } = await fetchSurveyTasks(props.batchId, {
      page: 1,
      page_size: 5,
    });
    const tasks = data.data?.items || [];
    for (const task of tasks) {
      if (!task.contractorUid) continue;
      const res = await fetchNearbySurveyParcels(props.batchId, task.contractorUid);
      const parcels = res.data?.data || [];
      const withGeometry = parcels.filter((item) => item.geometry);
      if (!withGeometry.length) continue;
      loadParcels(withGeometry);
      fitToParcels();
      return;
    }
  } catch (error) {
    // 定位失败不打断操作流程，用户仍可手动导入大地块。
    console.warn("缩放到首个承包户地块失败:", error);
  }
}

function handleDialogClosed() {
  stopDraw();
  bigSource.clear();
  edgeSource.clear();
  dirSource.clear();
  previewSource.clear();
  removeDraftLayers();
  draftLayers = [];
  destroyMap();
}

function resetState() {
  bigParcelGeometry.value = null;
  bigParcelName.value = "";
  bigParcelSourceFile.value = "";
  bigParcel3857Ring.value = [];
  direction.value = null;
  allocations.value = [];
  preview.value = null;
  previewRows.value = [];
  createdRows.value = [];
  createdVisible.value = false;
  drawMode.value = "";
  pickEdgeMode.value = false;
}

defineExpose({
  open() {
    resetState();
    visible.value = true;
  },
});

onBeforeUnmount(() => {
  stopDraw();
  removeDraftLayers();
  destroyMap();
});
</script>

<style scoped>
.bs-alert {
  margin-bottom: 10px;
}

.bs-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 10px;
}

.bs-toolbar-sep {
  font-size: 12px;
  color: #606266;
}

.bs-flex {
  flex: 1;
}

.bs-upload-btn {
  display: inline-flex;
  align-items: center;
  padding: 5px 11px;
  border: 1px solid var(--el-border-color);
  border-radius: 4px;
  font-size: 12px;
  cursor: pointer;
  color: var(--el-color-primary);
  background: #fff;
}

.bs-upload-btn:hover {
  border-color: var(--el-color-primary);
}

.bs-upload-input {
  display: none;
}

.bs-body {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 560px;
  gap: 10px;
  height: calc(88vh - 260px);
  min-height: 380px;
}

.bs-map-card {
  display: flex;
  flex-direction: column;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 6px;
  overflow: hidden;
  min-width: 0;
}

.bs-map-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px;
  font-size: 12px;
  color: #606266;
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.bs-basemap-select {
  width: 140px;
}

.bs-map {
  flex: 1;
  min-height: 0;
}

.bs-map-status {
  padding: 6px 10px;
  font-size: 12px;
  color: #606266;
  border-top: 1px solid var(--el-border-color-lighter);
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
}

.bs-status-ok {
  color: var(--el-color-success);
}

.bs-status-danger {
  color: var(--el-color-danger);
}

.bs-side {
  display: flex;
  flex-direction: column;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 6px;
  overflow: hidden;
  min-height: 0;
}

.bs-side-header {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  font-size: 13px;
  font-weight: 600;
  border-bottom: 1px solid var(--el-border-color-lighter);
}

.bs-table {
  flex: 1;
  min-height: 0;
}

.bs-name-cell {
  display: flex;
  align-items: center;
  gap: 6px;
}

.bs-name-missing {
  color: var(--el-color-danger);
}

.bs-candidates {
  font-size: 12px;
  color: var(--el-color-warning);
}

.bs-summary {
  border-top: 1px solid var(--el-border-color-lighter);
  padding: 8px 10px;
  font-size: 12px;
}

.bs-summary-row {
  display: flex;
  justify-content: space-between;
  line-height: 22px;
}

.bs-picker-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
}

.bs-picker-total {
  font-size: 12px;
  color: #606266;
}

.bs-picker-pagination {
  margin-top: 10px;
  justify-content: flex-end;
}
</style>
