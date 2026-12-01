<template>
  <div class="m-map">
    <div ref="mapEl" class="m-map__canvas"></div>

    <!-- 十字标（绘制模式，参考农地通：蓝色虚线十字居中，纯展示不挡手势；线条纤细少遮挡） -->
    <div v-if="drawing" class="m-map__crosshair">
      <svg viewBox="0 0 48 48" width="44" height="44">
        <line x1="24" y1="4" x2="24" y2="17" class="m-map__cross-line" />
        <line x1="24" y1="31" x2="24" y2="44" class="m-map__cross-line" />
        <line x1="4" y1="24" x2="17" y2="24" class="m-map__cross-line" />
        <line x1="31" y1="24" x2="45" y2="24" class="m-map__cross-line" />
        <circle cx="24" cy="24" r="2" fill="none" stroke="#1989fa" stroke-width="1.2" />
      </svg>
    </div>

    <!-- 左上：承包地图层显隐 + 清除临时图形 -->
    <div v-if="!drawing" class="m-map__tools m-map__tools--left">
      <button
        class="m-map__btn"
        :class="{ 'm-map__btn--active': parcelLayerVisible }"
        aria-label="显示/隐藏承包地图层"
        @click="toggleParcelLayer"
      >
        <van-icon name="eye-o" />
      </button>
      <button class="m-map__btn" aria-label="清除临时图形" @click="clearMeasure">
        <van-icon name="delete-o" />
      </button>
      <button class="m-map__btn" :class="{ 'm-map__btn--active': tifSheetVisible }" aria-label="叠加TIF影像" @click="openTifSheet">
        <svg viewBox="0 0 24 24" class="m-map__icon">
          <path d="M12 3.5 21 8l-9 4.5L3 8z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
          <path d="M4.5 12.5 12 16.2l7.5-3.7" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
          <path d="M4.5 16.5 12 20.2l7.5-3.7" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </button>
    </div>

    <!-- 右上：新增地块 / 测距 / 测面（纯图标；绘制中隐藏，参考农地通） -->
    <div v-if="!drawing" class="m-map__tools m-map__tools--right">
      <button class="m-map__btn" :class="{ 'm-map__btn--active': activeTool === 'add' }" aria-label="新增地块" @click="onAddParcelTap">
        <svg viewBox="0 0 24 24" class="m-map__icon">
          <path d="M4 19 7 6l7 2 5 8-9 4z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
          <path d="M17.5 2.5v6M14.5 5.5h6" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
        </svg>
      </button>
      <button class="m-map__btn" :class="{ 'm-map__btn--active': activeTool === 'distance' }" aria-label="测距" @click="toggleMeasure('distance')">
        <svg viewBox="0 0 24 24" class="m-map__icon">
          <rect x="2.5" y="8.5" width="19" height="7" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.8" />
          <path d="M7 8.5v3M11.5 8.5v4M16 8.5v3" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" />
        </svg>
      </button>
      <button class="m-map__btn" :class="{ 'm-map__btn--active': activeTool === 'area' }" aria-label="测面" @click="toggleMeasure('area')">
        <svg viewBox="0 0 24 24" class="m-map__icon">
          <path d="M5 17.5 7 7l6.5-2.5 7 5L18 17.5z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
          <circle cx="5" cy="17.5" r="1.6" fill="currentColor" />
          <circle cx="7" cy="7" r="1.6" fill="currentColor" />
          <circle cx="13.5" cy="4.5" r="1.6" fill="currentColor" />
          <circle cx="20.5" cy="9.5" r="1.6" fill="currentColor" />
          <circle cx="18" cy="17.5" r="1.6" fill="currentColor" />
        </svg>
      </button>
    </div>

    <!-- 右下：定位 / 底图（无缩放按钮，双指捏合即可缩放） -->
    <div class="m-map__tools m-map__tools--zoom">
      <button class="m-map__btn" :class="{ 'm-map__btn--active': locating }" aria-label="定位" @click="onLocate">
        <van-icon name="location-o" />
      </button>
      <button class="m-map__btn" aria-label="切换底图" @click="onSwitchBasemap">
        <svg viewBox="0 0 24 24" class="m-map__icon">
          <circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" stroke-width="1.8" />
          <path d="M3 12h18M12 3c3.2 3.6 3.2 14.4 0 18M12 3c-3.2 3.6-3.2 14.4 0 18" fill="none" stroke="currentColor" stroke-width="1.5" />
        </svg>
      </button>
    </div>

    <!-- 左下：坐标 + 比例尺（ScaleLine 渲染进这个容器） -->
    <div class="m-map__status">
      <div class="m-map__coord">{{ coordText }}</div>
      <div ref="scaleRef" class="m-map__scale"></div>
    </div>

    <!-- 测量/绘制结果条（绘制中实时刷新） -->
    <div v-if="measureResult" class="m-map__measure">
      <span>{{ measureResult }}</span>
      <van-button size="mini" plain type="danger" @click="clearMeasure">清除</van-button>
    </div>

    <!-- 绘制操作条（参考农地通：撤回 / 加点 / 完成） -->
    <div v-if="drawing" class="m-map__drawbar">
      <button class="m-map__circle m-map__circle--undo" aria-label="撤回上一个点" @click="undoPoint">
        <svg viewBox="0 0 24 24" width="20" height="20">
          <path d="M9 14 4 9l5-5" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
          <path d="M4 9h8a6 6 0 0 1 6 6v3" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round" />
        </svg>
      </button>
      <button class="m-map__circle m-map__circle--add" aria-label="在十字标处加点" @click="addPointAtCenter">
        <span class="m-map__ring"></span>
      </button>
      <button class="m-map__circle m-map__circle--done" aria-label="完成绘制" @click="finishDraw">
        <svg viewBox="0 0 24 24" width="22" height="22">
          <path d="M4 12.5 9.5 18 20 6.5" fill="none" stroke="#fff" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </button>
    </div>

    <div v-if="identifyLoading" class="m-map__loading">
      <van-loading type="spinner" size="20" />
    </div>

    <!-- 点选结果面板 -->
    <van-popup teleport="body"
      v-model:show="sheetVisible"
      position="bottom"
      round
      closeable
      :style="{ maxHeight: '62%' }"
      @closed="onSheetClosed"
    >
      <div v-if="parcel" class="m-map__sheet">
        <div class="m-map__sheet-head">
          <div class="m-map__sheet-title">{{ parcel.dkmc || "地块详情" }}</div>
          <div class="m-map__sheet-code">{{ parcel.dkbm }}</div>
        </div>
        <van-tabs v-model:active="activeTab" shrink>
          <van-tab title="地块">
            <van-cell-group inset>
              <van-cell title="地块名称" :value="text(parcel.dkmc)" />
              <van-cell title="合同面积" :value="area(parcel.htmj)" />
              <van-cell title="实测面积" :value="area(parcel.scmj)" />
              <van-cell title="地块类别" :value="parcelCategoryLabel(parcel.dklb)" />
              <van-cell title="土地类型" :value="landUseLabel(parcel.tdlylx)" />
              <van-cell title="地力等级" :value="landGradeLabel(parcel.dldj)" />
              <van-cell title="基本农田" :value="yesNoLabel(parcel.sfjbnt)" />
              <van-cell title="地块地址" :value="text(parcel.dkdz)" />
            </van-cell-group>
          </van-tab>
          <van-tab title="承包方">
            <van-cell-group inset>
              <van-cell title="承包方" :value="text(parcel.cbfmc)" />
              <van-cell title="承包方编码" :value="text(parcel.cbfbm)" />
              <van-cell title="承包方类型" :value="contractorTypeLabel(parcel.cbflx)" />
              <van-cell title="证件号码" :value="text(parcel.cbfzjhm)" />
              <van-cell title="联系电话" :value="text(parcel.cbflxdh)" />
              <van-cell title="承包方地址" :value="text(parcel.cbfdz)" />
              <van-cell title="发包方" :value="text(parcel.fbfmc)" />
            </van-cell-group>
          </van-tab>
          <van-tab :title="`成员(${(parcel.familyMembers || []).length})`">
            <van-cell-group inset>
              <template v-if="(parcel.familyMembers || []).length">
                <van-cell
                  v-for="(member, index) in parcel.familyMembers"
                  :key="index"
                  :title="text(member.name)"
                  :label="`${relationLabel(member.relationToHead)} · ${text(member.idNo)}`"
                  :value="member.isCoOwner === '1' ? '共有人' : ''"
                />
              </template>
              <van-cell v-else title="暂无家庭成员信息" />
            </van-cell-group>
          </van-tab>
          <van-tab title="合同">
            <template v-if="parcel.contract">
              <van-cell-group inset>
                <van-cell title="合同编码" :value="text(parcel.contract.cbhtbm)" />
                <van-cell title="原合同编码" :value="text(parcel.contract.ycbhtbm)" />
                <van-cell title="承包方式" :value="text(parcel.contract.cbfs)" />
                <van-cell title="承包起" :value="date(parcel.contract.cbqxq)" />
                <van-cell title="承包止" :value="date(parcel.contract.cbqxz)" />
                <van-cell title="签订时间" :value="date(parcel.contract.qdsj)" />
                <van-cell title="合同总面积" :value="area(parcel.contract.htzmj)" />
                <van-cell title="承包地块总数" :value="text(parcel.contract.cbdkzs)" />
              </van-cell-group>
            </template>
            <van-cell-group v-else inset>
              <van-cell title="暂无合同信息" />
            </van-cell-group>
          </van-tab>
        </van-tabs>
      </div>
    </van-popup>

    <!-- 叠加TIF影像（本地文件 / 服务器影像，与 PC 端同源能力） -->
    <van-popup teleport="body" v-model:show="tifSheetVisible" position="bottom" round closeable :style="{ maxHeight: '72%' }">
      <div class="m-map__tif">
        <div class="m-map__tif-head">
          <div class="m-map__tif-title">叠加TIF影像</div>
          <div class="m-map__tif-actions">
            <van-button size="small" round plain type="primary" icon="plus" :loading="tifLoading" @click="pickLocalTif">本地文件</van-button>
            <van-button size="small" round plain icon="replay" :loading="serverTifLoading" @click="refreshServerTifs">刷新</van-button>
          </div>
        </div>
        <input ref="tifInputRef" type="file" accept=".tif,.tiff" hidden @change="onLocalTifChange" />
        <div class="m-map__tif-list">
          <div v-if="!serverTifItems.length" class="m-map__tif-empty">
            服务器上还没有影像。可在 PC 控制中心「TIF 金字塔转换」后发布，或在此直接上传本地文件。
          </div>
          <div v-for="item in serverTifItems" :key="item.id" class="m-map__tif-card">
            <div class="m-map__tif-info">
              <div class="m-map__tif-name">{{ item.name }}</div>
              <div class="m-map__tif-meta">
                <span class="m-map__tif-tag">EPSG:{{ item.epsg ?? "未知" }}</span>
                <span class="m-map__tif-tag" :class="{ 'm-map__tif-tag--warn': !item.hasOverviews }">
                  {{ item.hasOverviews ? "有金字塔" : "无金字塔" }}
                </span>
              </div>
            </div>
            <van-button size="small" round type="primary" :disabled="tifLoading" @click="loadServerTif(item)">加载</van-button>
          </div>
        </div>
        <template v-if="tifLayers.length">
          <div class="m-map__tif-section">已叠加（{{ tifLayers.length }}）</div>
          <div v-for="entry in tifLayers" :key="entry.id" class="m-map__tif-card">
            <div class="m-map__tif-info">
              <div class="m-map__tif-name">{{ entry.name }}</div>
              <div class="m-map__tif-meta">{{ entry.epsg }}</div>
            </div>
            <div class="m-map__tif-ops">
              <van-button size="small" round plain @click="toggleTif(entry)">{{ entry.visible ? "隐藏" : "显示" }}</van-button>
              <van-button size="small" round plain type="danger" @click="removeTif(entry)">移除</van-button>
            </div>
          </div>
        </template>
        <div class="m-map__tif-hint">提示：建议使用内嵌金字塔的影像（如控制中心转换后的 *_web.tif），加载快且省流量。</div>
      </div>
    </van-popup>

    <!-- 新增地块：选择挂接户 -->
    <van-popup teleport="body" v-model:show="taskPickerVisible" position="bottom" round :style="{ maxHeight: '70%' }">
      <div class="m-map__picker">
        <div class="m-map__picker-head">选择挂接的调查户</div>
        <van-field
          class="m-map__picker-fixed"
          :model-value="activeBatchLabel"
          label="批次"
          readonly
          is-link
          placeholder="请选择批次"
          @click="batchPickerVisible = true"
        />
        <van-search
          class="m-map__picker-fixed m-map__picker-search"
          v-model="pickerKeyword"
          placeholder="搜索承包方名称 / 编码"
          clearable
          @update:model-value="onPickerKeywordInput"
          @clear="onPickerKeywordInput"
        />
        <div class="m-map__picker-list">
          <van-cell
            v-for="task in pickerTasks"
            :key="`${task.batchId}-${task.contractorUid}`"
            :title="task.cbfmc || '（未命名）'"
            :label="taskSubtitle(task)"
            is-link
            @click="onPickTask(task)"
          />
          <van-empty
            v-if="!pickerTasks.length && !pickerLoading"
            :description="pickerKeyword ? '未找到匹配的调查户' : '该批次暂无待调查任务'"
          />
          <div v-if="pickerLoading" class="m-map__picker-loading"><van-loading type="spinner" /></div>
        </div>
      </div>
    </van-popup>

    <van-popup teleport="body" v-model:show="batchPickerVisible" position="bottom" round>
      <van-picker
        :columns="batchColumns"
        title="选择批次"
        @confirm="onBatchConfirm"
        @cancel="batchPickerVisible = false"
      />
    </van-popup>

    <!-- 新增地块：绘制结果确认 -->
    <van-popup teleport="body" v-model:show="addFormVisible" position="bottom" round :style="{ maxHeight: '80%' }" closeable>
      <div class="m-map__addform">
        <div class="m-map__addform-title">新增地块 · {{ addForm.cbfmc || "未选户" }}</div>
        <van-form @submit="onAddParcelSubmit">
          <van-cell-group inset>
            <van-field v-model="addForm.dkbm" label="地块编码" required placeholder="地块编码" :rules="[{ required: true, message: '请填写地块编码' }]" />
            <van-field v-model="addForm.dkmc" label="地块名称" required placeholder="地块名称" :rules="[{ required: true, message: '请填写地块名称' }]" />
            <van-field v-model="addForm.areaMuText" label="绘制面积" readonly placeholder="绘制后自动计算" />
            <van-field
              v-model="addForm.scmjText"
              label="面积(㎡)"
              required
              type="number"
              :readonly="!addForm.scmjEditable"
              placeholder="实测面积（平方米）"
              :rules="[{ required: true, message: '请填写实测面积' }]"
            />
            <van-field
              :model-value="addForm.dklbLabel"
              label="地块类别"
              readonly
              is-link
              placeholder="请选择"
              @click="openDictPicker('dklb')"
            />
            <van-field
              :model-value="addForm.dldjLabel"
              label="地力等级"
              readonly
              is-link
              placeholder="请选择"
              @click="openDictPicker('dldj')"
            />
            <van-field
              :model-value="addForm.tdytLabel"
              label="土地用途"
              readonly
              is-link
              placeholder="请选择"
              @click="openDictPicker('tdyt')"
            />
          </van-cell-group>
          <div class="m-map__addform-foot">
            <van-button block plain @click="redrawParcel">重新绘制</van-button>
            <van-button block type="primary" native-type="submit" :loading="saving">校验并保存</van-button>
          </div>
        </van-form>
      </div>
    </van-popup>

    <!-- 字典选择 -->
    <van-popup teleport="body" v-model:show="dictPickerVisible" position="bottom" round>
      <van-picker
        :columns="dictColumns"
        :title="dictPickerTitle"
        @confirm="onDictConfirm"
        @cancel="dictPickerVisible = false"
      />
    </van-popup>
  </div>
</template>

<script setup>
/**
 * 移动端地图（参考农地通布局：全屏地图 + 四角悬浮控件，无导航栏、无滚动条）。
 *
 * 数据链路：
 * - 底图/图层数据：`GET /map-layers`（与 PC 端 GisView 同一份配置，含兜底）；
 * - 点选：WMS GetFeatureInfo（见 ../map/parcelIdentify.js，与 PC 端同源口径）
 *   → dkbm → `GET /gis/parcels/{dkbm}`（自带数据权限，越权后端 403）；
 * - 高亮：详情自带 geometry（GeoJSON EPSG:4326，ST_AsGeoJSON 产出），
 *   转 EPSG:3857 加高亮层并 fit；
 * - 定位：native/location.js（原生定位失败自动兜底 WebView navigator.geolocation，
 *   覆盖无 Google Play 服务的国产机型）；
 * - 测距/测面/新增地块：**十字标绘制模式**（参考农地通）——地图中央出现十字标，
 *   拖动地图把十字标对准目标位置，底部「加点」落点，「撤回」回退，「完成」结束。
 *   不用手指直接点图（手指接触面积大、精度低）。测量口径 ol/sphere 测地线，
 *   与 PC 端 GisView 同源。
 *   ⛔ 农地通的对应功能在其原生 so 层，反编译拿不到实现，这里按我们自己的管线写；
 * - 新增地块：选挂接户（批次+任务）→ 十字标画多边形 → `GET .../parcels/next-code`
 *   → `POST .../parcels/validate-geometry`（面积+压盖预检）→ `POST .../parcels/persist`
 *   （type=add_parcel）。写权限/归属/重叠/面积由后端全量校验，前端只做预检与提示。
 *
 * keep-alive：本页在 MobileLayout 的 include 名单里，切 tab 不重建地图。
 */
import { computed, onActivated, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { Map as OlMap } from "ol";
import View from "ol/View";
import Feature from "ol/Feature";
import Point from "ol/geom/Point";
import LineString from "ol/geom/LineString";
import Polygon from "ol/geom/Polygon";
import GeoJSON from "ol/format/GeoJSON";
import VectorLayer from "ol/layer/Vector";
import { unByKey } from "ol/Observable";
import { fromLonLat, toLonLat } from "ol/proj";
import { Vector as VectorSource } from "ol/source";
import CircleStyle from "ol/style/Circle";
import Stroke from "ol/style/Stroke";
import Fill from "ol/style/Fill";
import Style from "ol/style/Style";
import ScaleLine from "ol/control/ScaleLine";
import { getArea, getLength } from "ol/sphere";
import {
  createBasemapLayer,
  createOperationalLayersForRow,
  ensurePrimaryGeoServerLayer,
} from "../../composables/useGisLayerFactory";
import { createLocalTifLayer } from "../../composables/useGisTifLayer";
import { useDictionary } from "../../composables/useDictionary";
import { fetchGisParcel } from "../../api/gis";
import { fetchMapConfig } from "../../api/system";
import { fetchMapLayers } from "../../api/mapLayer";
import { fetchTifImageryList, tifImageryFileUrl } from "../../api/tifImagery";
import {
  fetchSurveyBatches,
  fetchSurveyParcels,
  fetchSurveyResult,
  fetchSurveyTasks,
  generateNextSurveyParcelCode,
  persistSurveyPendingOperation,
  validateSurveyParcelGeometry,
} from "../../api/survey";
import { vectorLayerConfigs as fallbackVectors, basemapConfigs as fallbackBasemaps } from "../../config/mapLayers";
import { resolveServerUrl } from "../../api/serverConfig";
import { useAuthStore } from "../../stores/auth";
import { getCurrentPosition, describeAccuracy } from "../native/location.js";
import { identifyParcelAt } from "../map/parcelIdentify.js";
import {
  VanButton,
  VanCell,
  VanCellGroup,
  VanEmpty,
  VanField,
  VanForm,
  VanIcon,
  VanLoading,
  VanPicker,
  VanPopup,
  VanSearch,
  VanTab,
  VanTabs,
  showToast,
} from "../ui.js";

const SQM_PER_MU = 666.6667;

// ---- 字典翻译（口径与 PC 端 GisPropertyPanel 一致）----
const { labelOf: contractorTypeLabel, options: contractorTypeOptions } = useDictionary("nyt2539_c16_contractor_type");
const { labelOf: parcelCategoryLabel, options: parcelCategoryOptions } = useDictionary("nyt2539_c07_parcel_category");
const { labelOf: landGradeLabel, options: landGradeOptions } = useDictionary("nyt2539_c08_land_grade");
const { labelOf: landUseLabel, options: landUseOptions } = useDictionary("nyt2539_c09_land_use");
const { labelOf: yesNoLabel } = useDictionary("nyt2539_c19_yes_no");
const { labelOf: relationLabel } = useDictionary("nyt2539_c20_relation_to_head");

// ---- 地图状态 ----
const mapEl = ref(null);
const scaleRef = ref(null);
const mapRef = ref(null);
const locating = ref(false);
const identifyLoading = ref(false);
const sheetVisible = ref(false);
const activeTab = ref(0);
const parcel = ref(null);
const parcelLayerVisible = ref(true);
const coordText = ref("");

const basemapRows = ref([]);
const operationalLayers = [];
const basemapLayerInstances = new Map();
let activeBasemapKey = "";
let highlightLayer = null;
let locationMarkerLayer = null;
let identifySeq = 0;

// ---- 工具状态 ----
const activeTool = ref(""); // "" | "distance" | "area" | "add"

// ---- 十字标绘制（测距/测面/新增地块统一交互，参考农地通） ----
const drawing = ref(false);
const measureResult = ref("");
const drawPoints = ref([]); // 已落下的点（EPSG:3857 地图坐标）
let drawMode = ""; // 'distance' | 'area' | 'add'
let sketchLayer = null;
let sketchSource = null;
let sketchColor = "#ff976a";
let sketchFill = "rgba(255, 151, 106, 0.15)";
let viewChangeKey = null;
const DRAW_MIN_POINTS = { distance: 2, area: 3, add: 3 };

// ---- 新增地块 ----
const authStore = useAuthStore();
const isAdmin = computed(() => authStore.user?.dataScope === "all");
const taskPickerVisible = ref(false);
const batchPickerVisible = ref(false);
const pickerLoading = ref(false);
const pickerTasks = ref([]);
const batches = ref([]);
const activeBatchId = ref(null);
const addParcelTask = ref(null); // { batchId, contractorUid, cbfmc, batchName }
const addFormVisible = ref(false);
const saving = ref(false);
const addForm = ref({
  dkbm: "",
  dkmc: "",
  scmjText: "",
  areaMuText: "",
  scmjEditable: false,
  dklb: "",
  dklbLabel: "",
  dldj: "",
  dldjLabel: "",
  tdyt: "",
  tdytLabel: "",
  cbfmc: "",
});
let draftGeometry = null; // GeoJSON（EPSG:4326）

const activeBatchLabel = computed(
  () => batches.value.find((item) => item.id === activeBatchId.value)?.batchName || "",
);
const batchColumns = computed(() =>
  batches.value.map((item) => ({ text: item.batchName || `批次 ${item.id}`, value: item.id })),
);

// ---- 挂接户搜索（服务端 keyword，防抖触发）----
const pickerKeyword = ref("");
let pickerSearchTimer = null;

function onPickerKeywordInput() {
  clearTimeout(pickerSearchTimer);
  pickerSearchTimer = setTimeout(() => loadPickerTasks(), 400);
}

/** 列表副标题：承包方编码 + 组名/地址（替代无意义的 GUID） */
function taskSubtitle(task) {
  const parts = [];
  if (task.cbfbm) parts.push(task.cbfbm);
  if (task.groupRegionName) parts.push(task.groupRegionName);
  else if (task.cbfdz) parts.push(task.cbfdz);
  return parts.join(" · ") || " ";
}

// ---- 字典选择器 ----
const dictPickerVisible = ref(false);
const dictPickerField = ref("");
const dictPickerTitle = computed(
  () => ({ dklb: "地块类别", dldj: "地力等级", tdyt: "土地用途" }[dictPickerField.value] || "选择"),
);
const dictOptionsMap = computed(() => ({
  dklb: parcelCategoryOptions.value,
  dldj: landGradeOptions.value,
  tdyt: landUseOptions.value,
}));
const dictColumns = computed(() =>
  (dictOptionsMap.value[dictPickerField.value] || []).map((item) => ({ text: item.label, value: item.value })),
);

function openDictPicker(field) {
  if (!(dictOptionsMap.value[field] || []).length) {
    showToast("字典加载中，请稍候再试");
    return;
  }
  dictPickerField.value = field;
  dictPickerVisible.value = true;
}

function onDictConfirm({ selectedOptions }) {
  const option = selectedOptions?.[0];
  if (option) {
    addForm.value[`${dictPickerField.value}Label`] = option.text;
    addForm.value[dictPickerField.value] = option.value;
  }
  dictPickerVisible.value = false;
}

// ---- 展示工具 ----
function text(value) {
  return value === undefined || value === null || String(value).trim() === "" ? "—" : String(value);
}
function area(value) {
  return value === null || value === undefined || value === "" ? "—" : `${value} 亩`;
}
function date(value) {
  return value ? String(value) : "—";
}

// ---- 底图 ----
async function loadBasemaps() {
  try {
    const { data } = await fetchMapLayers({ enabledOnly: true });
    const rows = (data.data || []).filter((item) => item.category === "basemap");
    basemapRows.value = rows.length ? rows : fallbackBasemaps.map((item) => ({ ...item }));
  } catch (_error) {
    basemapRows.value = fallbackBasemaps.map((item) => ({ ...item }));
  }
}

async function applyBasemap(key) {
  const config = basemapRows.value.find((item) => item.key === key);
  if (!config || !mapRef.value) return;
  try {
    let layer = basemapLayerInstances.get(key);
    if (!layer) {
      layer = createBasemapLayer(config);
      basemapLayerInstances.set(key, layer);
    }
    // 底图必须在最底层：addLayer 是追加到顶部，需要 insertAt(0)
    mapRef.value.getLayers().insertAt(0, layer);
    basemapLayerInstances.forEach((instance, instanceKey) => {
      instance.setVisible(instanceKey === key);
    });
    activeBasemapKey = key;
  } catch (error) {
    console.error("切换底图失败", config.key, error);
    showToast(`底图"${config.name}"初始化失败`);
  }
}

function onSwitchBasemap() {
  if (!basemapRows.value.length) return;
  const index = basemapRows.value.findIndex((item) => item.key === activeBasemapKey);
  const next = basemapRows.value[(index + 1) % basemapRows.value.length]?.key;
  if (next) {
    applyBasemap(next);
  }
}

// ---- 业务图层 ----
/**
 * ⛔ 把相对 serviceUrl（`/geoserver/...`）解析成绝对地址。
 *
 * 后端存的 serviceUrl 是相对路径，PC 端页面由后端 serve（同源）能直接用；
 * 但 Capacitor WebView 页面源是 `http://localhost`，相对路径会打到 WebView
 * 本地资源服务上 → 瓦片/GFI 全部 404，表现为"承包地图层看不见"。
 * 统一在创建图层前换成「服务器设置」里配置的后端绝对地址。
 */
function absolutizeServiceUrls(rows) {
  return rows.map((row) => {
    const needsFix = String(row.serviceUrl || "").startsWith("/")
      || (row.serviceConfigs || []).some((sc) => String(sc.serviceUrl || "").startsWith("/"));
    if (!needsFix) return row;
    return {
      ...row,
      serviceUrl: resolveServerUrl(row.serviceUrl),
      serviceConfigs: (row.serviceConfigs || []).map((sc) => ({
        ...sc,
        serviceUrl: resolveServerUrl(sc.serviceUrl),
      })),
    };
  });
}

async function loadOperationalLayers() {
  let rows = [];
  try {
    const { data } = await fetchMapLayers({ enabledOnly: true });
    rows = ensurePrimaryGeoServerLayer(data.data || []);
  } catch (_error) {
    rows = ensurePrimaryGeoServerLayer(fallbackVectors);
  }
  rows = absolutizeServiceUrls(rows);
  const target = rows.filter((item) => item.key === "survey_dk_result" && item.enabled !== false);
  for (const config of target) {
    try {
      const created = await createOperationalLayersForRow(config);
      for (const { layer } of created) {
        layer.setVisible(config.visible);
        operationalLayers.push(layer);
        mapRef.value?.addLayer(layer);
      }
    } catch (error) {
      console.error("业务图层初始化失败", config.key, error);
    }
  }
  if (!operationalLayers.length) {
    showToast("承包地图层未配置或初始化失败");
  }
}

function toggleParcelLayer() {
  const next = !parcelLayerVisible.value;
  parcelLayerVisible.value = next;
  operationalLayers.forEach((layer) => layer.setVisible(next));
}

// ---- 叠加TIF影像（本地文件 / 服务器影像，与 PC 端 GisView/调查录入同源能力） ----
const tifSheetVisible = ref(false);
const tifLoading = ref(false);
const tifInputRef = ref(null);
const tifLayers = ref([]); // [{ id, name, epsg, hasOverviews, layer, visible }]
const serverTifItems = ref([]);
const serverTifLoading = ref(false);

function openTifSheet() {
  tifSheetVisible.value = true;
  refreshServerTifs();
}

function pickLocalTif() {
  tifInputRef.value?.click();
}

async function refreshServerTifs() {
  serverTifLoading.value = true;
  try {
    const { data } = await fetchTifImageryList();
    serverTifItems.value = data.data || [];
  } catch (_error) {
    serverTifItems.value = [];
    showToast("服务器影像列表加载失败");
  } finally {
    serverTifLoading.value = false;
  }
}

async function addTifLayer(source, name) {
  if (!mapRef.value || tifLoading.value) return;
  tifLoading.value = true;
  try {
    const result = await createLocalTifLayer(source, { viewProjectionCode: "EPSG:3857", name });
    const entry = {
      id: `tif_${Date.now()}_${tifLayers.value.length}`,
      name: result.fileName,
      epsg: result.sourceProjectionCode,
      hasOverviews: result.hasOverviews,
      layer: result.layer,
      visible: true,
    };
    tifLayers.value.push(entry);
    // 插到底图之上、承包地矢量之下（basemapLayerInstances.size = 全部底图实例的占位数）
    mapRef.value.getLayers().insertAt(basemapLayerInstances.size, result.layer);
    if (result.extent) {
      mapRef.value.getView().fit(result.extent, { padding: [40, 40, 40, 40], maxZoom: 19 });
    }
    showToast(`已加载 ${result.fileName}（${result.sourceProjectionCode}）`);
    if (result.hasOverviews === false) {
      showToast({ type: "fail", message: `${result.fileName} 无内嵌金字塔，低缩放浏览会卡顿，建议先转换`, duration: 4000 });
    }
    tifSheetVisible.value = false;
  } catch (error) {
    console.error("TIF 加载失败:", error);
    showToast(error?.message || "TIF 加载失败");
  } finally {
    tifLoading.value = false;
  }
}

function onLocalTifChange(event) {
  const file = event.target.files?.[0];
  event.target.value = "";
  if (file) {
    addTifLayer(file, file.name);
  }
}

function loadServerTif(item) {
  // 影像文件接口免鉴权，URL 用「服务器设置」里的后端地址拼绝对路径（WebView 内相对路径打不到后端）
  addTifLayer(resolveServerUrl(tifImageryFileUrl(item.id)), item.name);
}

function toggleTif(entry) {
  entry.layer.setVisible(entry.visible);
}

function removeTif(entry) {
  mapRef.value?.removeLayer(entry.layer);
  entry.layer.getSource()?.dispose?.();
  tifLayers.value = tifLayers.value.filter((item) => item !== entry);
  showToast("已移除");
}

// ---- 高亮与选中 ----
function ensureHighlightLayer() {
  if (!highlightLayer) {
    highlightLayer = new VectorLayer({
      source: new VectorSource(),
      style: new Style({
        stroke: new Stroke({ color: "#1989fa", width: 2.5 }),
        fill: new Fill({ color: "rgba(25, 137, 250, 0.15)" }),
      }),
      zIndex: 50,
    });
    mapRef.value.addLayer(highlightLayer);
  }
  return highlightLayer;
}

function highlightGeometry(geometry) {
  const layer = ensureHighlightLayer();
  const source = layer.getSource();
  source.clear();
  if (!geometry) return;
  try {
    const format = new GeoJSON();
    const feature = format.readFeature(geometry, {
      dataProjection: "EPSG:4326",
      featureProjection: mapRef.value.getView().getProjection(),
    });
    source.addFeature(feature);
    const extent = feature.getGeometry()?.getExtent();
    if (extent && extent.every(Number.isFinite)) {
      mapRef.value.getView().fit(extent, { padding: [80, 40, 300, 40], duration: 400, maxZoom: 18 });
    }
  } catch (error) {
    console.warn("地块几何高亮失败", error);
  }
}

function clearSelection() {
  parcel.value = null;
  sheetVisible.value = false;
  highlightLayer?.getSource()?.clear();
}

async function loadParcelDetail(dkbm, geometry) {
  const seq = ++identifySeq;
  identifyLoading.value = true;
  try {
    const { data } = await fetchGisParcel(dkbm);
    if (seq !== identifySeq) return; // 已被更新的点选覆盖
    const detail = data?.data;
    if (!detail) {
      showToast(`地块 ${dkbm} 无调查结果数据`);
      clearSelection();
      return;
    }
    parcel.value = detail;
    activeTab.value = 0;
    sheetVisible.value = true;
    highlightGeometry(geometry || detail.geometry);
  } catch (error) {
    const status = error?.response?.status;
    if (status === 403) {
      showToast("地块不在当前数据权限范围内");
    } else {
      showToast(error?.response?.data?.detail || "地块详情加载失败");
    }
    clearSelection();
  } finally {
    if (seq === identifySeq) {
      identifyLoading.value = false;
    }
  }
}

// ---- 定位 ----
function ensureLocationMarkerLayer() {
  if (!locationMarkerLayer) {
    locationMarkerLayer = new VectorLayer({
      source: new VectorSource(),
      style: new Style({
        image: new CircleStyle({
          radius: 7,
          fill: new Fill({ color: "#ee0a24" }),
          stroke: new Stroke({ color: "#fff", width: 2 }),
        }),
      }),
      zIndex: 60,
    });
    mapRef.value.addLayer(locationMarkerLayer);
  }
  return locationMarkerLayer;
}

async function onLocate() {
  locating.value = true;
  showToast("正在定位…");
  try {
    const position = await getCurrentPosition({ enableHighAccuracy: true, timeout: 12000 });
    const coordinate = fromLonLat([position.longitude, position.latitude]);
    const layer = ensureLocationMarkerLayer();
    layer.getSource().clear();
    layer.getSource().addFeature(new Feature({ geometry: new Point(coordinate) }));
    mapRef.value.getView().animate({ center: coordinate, zoom: 17, duration: 500 });
    showToast(describeAccuracy(position.accuracy));
  } catch (error) {
    showToast(error?.message || "定位失败");
  } finally {
    locating.value = false;
  }
}

// ---- 十字标绘制：草图渲染 ----
// 总原则：绘制层尽量轻，不挡底图 —— 节点空心圆、线细、填充极淡
function sketchStyle(feature) {
  const kind = feature.get("kind");
  if (kind === "point") {
    return new Style({
      image: new CircleStyle({
        radius: 4.5,
        fill: new Fill({ color: "rgba(255, 255, 255, 0.08)" }),
        stroke: new Stroke({ color: sketchColor, width: 1.6 }),
      }),
    });
  }
  if (kind === "preview") {
    return new Style({
      stroke: new Stroke({ color: sketchColor, width: 1.2, lineDash: [6, 6] }),
    });
  }
  return new Style({
    stroke: new Stroke({ color: sketchColor, width: 2 }),
    fill: new Fill({ color: sketchFill }),
  });
}

function ensureSketchLayer() {
  if (!sketchLayer) {
    sketchSource = new VectorSource();
    sketchLayer = new VectorLayer({
      source: sketchSource,
      style: sketchStyle,
      zIndex: 58,
    });
    mapRef.value.addLayer(sketchLayer);
  }
  return sketchLayer;
}

function renderSketch() {
  ensureSketchLayer();
  sketchSource.clear();
  const pts = drawPoints.value;
  const center = mapRef.value?.getView()?.getCenter();
  for (const coord of pts) {
    sketchSource.addFeature(new Feature({ kind: "point", geometry: new Point(coord) }));
  }
  if (pts.length >= 2) {
    sketchSource.addFeature(new Feature({ kind: "line", geometry: new LineString(pts) }));
  }
  // Polygon 构造时会自动闭合首尾
  if (drawMode !== "distance" && pts.length >= 3) {
    sketchSource.addFeature(new Feature({ kind: "polygon", geometry: new Polygon([pts]) }));
  }
  // 预览段：最后一点 → 当前十字标（地图中心）
  if (pts.length >= 1 && center) {
    sketchSource.addFeature(new Feature({ kind: "preview", geometry: new LineString([pts[pts.length - 1], center]) }));
  }
  updateLiveMeasure();
}

function updateLiveMeasure() {
  if (!drawMode) return;
  const pts = drawPoints.value;
  const min = DRAW_MIN_POINTS[drawMode];
  if (pts.length < min) {
    measureResult.value = `至少需要 ${min} 个点`;
    return;
  }
  if (drawMode === "distance") {
    const meters = getLength(new LineString(pts));
    measureResult.value =
      meters >= 1000 ? `距离：${(meters / 1000).toFixed(3)} km` : `距离：${meters.toFixed(1)} m`;
  } else {
    const areaSqm = Math.abs(getArea(new Polygon([pts])));
    measureResult.value = `面积：${areaSqm.toFixed(1)} ㎡（${(areaSqm / SQM_PER_MU).toFixed(2)} 亩）`;
  }
}

function enterDraw(mode) {
  const map = mapRef.value;
  if (!map) return;
  drawMode = mode;
  sketchColor = mode === "add" ? "#07c160" : "#ff976a";
  // 填充极淡，不挡底图（绘制准确性优先）
  sketchFill = mode === "add" ? "rgba(7, 193, 96, 0.06)" : "rgba(255, 151, 106, 0.08)";
  drawPoints.value = [];
  drawing.value = true;
  measureResult.value = "";
  clearSelection();
  renderSketch();
  // 视图中心变化（拖动/惯性）→ 刷新预览段，十字标始终对准最新中心
  viewChangeKey = map.getView().on("change:center", () => renderSketch());
}

function exitDrawMode({ keepSketch = false, keepResult = false } = {}) {
  if (viewChangeKey) {
    unByKey(viewChangeKey);
    viewChangeKey = null;
  }
  drawMode = "";
  drawing.value = false;
  drawPoints.value = [];
  if (!keepSketch && sketchSource) {
    sketchSource.clear();
  }
  if (!keepResult) {
    measureResult.value = "";
  }
}

function addPointAtCenter() {
  if (!drawing.value) return;
  const center = mapRef.value.getView().getCenter();
  drawPoints.value = [...drawPoints.value, center.slice()];
  renderSketch();
}

function undoPoint() {
  if (!drawing.value || !drawPoints.value.length) return;
  drawPoints.value = drawPoints.value.slice(0, -1);
  renderSketch();
}

function finishDraw() {
  const min = DRAW_MIN_POINTS[drawMode] || 3;
  if (drawPoints.value.length < min) {
    showToast(`至少需要 ${min} 个点才能完成`);
    return;
  }
  if (drawMode === "add") {
    const polygon3857 = new Polygon([drawPoints.value]);
    draftGeometry = new GeoJSON().writeGeometryObject(polygon3857.clone().transform("EPSG:3857", "EPSG:4326"));
    // 保留已完成的草图（绿色多边形），直到保存或重绘
    exitDrawMode({ keepSketch: true });
    openAddParcelForm();
  } else {
    // 测量结束：保留草图和结果条，activeTool 复位
    exitDrawMode({ keepSketch: true, keepResult: true });
    activeTool.value = "";
  }
}

function toggleMeasure(mode) {
  if (activeTool.value === mode) {
    if (drawing.value) {
      // 绘制中再点 = 取消本次绘制
      exitDrawMode();
      activeTool.value = "";
    } else {
      // 已有测量结果，再点 = 清掉重来入口态
      sketchSource?.clear();
      measureResult.value = "";
      activeTool.value = "";
    }
    return;
  }
  exitOtherTools(mode);
  activeTool.value = mode;
  enterDraw(mode);
}

function clearMeasure() {
  if (drawing.value) {
    // 绘制中点「清除」= 取消本次绘制
    const wasMeasure = drawMode !== "add";
    exitDrawMode();
    if (wasMeasure) {
      activeTool.value = "";
    }
    return;
  }
  measureResult.value = "";
  sketchSource?.clear();
  // 顺带清掉点选高亮和定位红点等临时图形
  highlightLayer?.getSource()?.clear();
  locationMarkerLayer?.getSource()?.clear();
  parcel.value = null;
  sheetVisible.value = false;
}

// ---- 新增地块 ----
function exitOtherTools(next) {
  if (activeTool.value === "distance" || activeTool.value === "area") {
    exitDrawMode();
  }
  if (activeTool.value === "add" && next !== "add") {
    stopAddParcelDraw();
  }
}

function stopAddParcelDraw() {
  exitDrawMode();
  draftGeometry = null;
  if (activeTool.value === "add") {
    activeTool.value = "";
  }
}

async function loadPickerBatches() {
  if (batches.value.length) return;
  try {
    const { data } = await fetchSurveyBatches({ page: 1, page_size: 50 });
    batches.value = data?.data?.items || [];
    const preferred = batches.value.find((item) => item.status === "active") || batches.value[0] || null;
    activeBatchId.value = preferred?.id ?? null;
  } catch (error) {
    showToast(error?.response?.data?.detail || "批次加载失败");
  }
}

async function loadPickerTasks() {
  if (!activeBatchId.value) {
    pickerTasks.value = [];
    return;
  }
  pickerLoading.value = true;
  try {
    const params = { page: 1, page_size: 50 };
    // 与待调查页同口径：普通调查员只看名下任务（新增地块本来就需要任务写权限）
    if (!isAdmin.value) {
      params.mine = 1;
    }
    if (pickerKeyword.value.trim()) {
      params.keyword = pickerKeyword.value.trim();
    }
    const { data } = await fetchSurveyTasks(activeBatchId.value, params);
    pickerTasks.value = (data?.data?.items || []).filter(
      (item) => !["confirmed", "skipped", "deregistered"].includes(item.taskStatus),
    );
  } catch (error) {
    showToast(error?.response?.data?.detail || "任务加载失败");
    pickerTasks.value = [];
  } finally {
    pickerLoading.value = false;
  }
}

function onBatchConfirm({ selectedOptions }) {
  activeBatchId.value = selectedOptions?.[0]?.value ?? null;
  batchPickerVisible.value = false;
  loadPickerTasks();
}

async function onAddParcelTap() {
  if (activeTool.value === "add") {
    // 绘制中再点一次 = 取消绘制
    if (drawing.value) {
      stopAddParcelDraw();
    }
    return;
  }
  exitOtherTools("");
  taskPickerVisible.value = true;
  await loadPickerBatches();
  await loadPickerTasks();
}

function onPickTask(task) {
  addParcelTask.value = {
    batchId: String(task.batchId),
    contractorUid: String(task.contractorUid),
    cbfmc: task.cbfmc || "",
  };
  taskPickerVisible.value = false;
  startAddParcelDraw();
}

function startAddParcelDraw() {
  if (!mapRef.value || !addParcelTask.value) return;
  activeTool.value = "add";
  draftGeometry = null;
  enterDraw("add");
  showToast("拖动地图对准十字标，点「加点」逐点勾勒，点 ✓ 完成");
}

function redrawParcel() {
  addFormVisible.value = false;
  draftGeometry = null;
  startAddParcelDraw();
}

async function openAddParcelForm() {
  const task = addParcelTask.value;
  if (!task || !draftGeometry) return;
  // 用测地线口径算绘制面积（与测量工具、后端一致）
  const projected = new Polygon(
    draftGeometry.coordinates.map((ring) => ring.map(([lng, lat]) => fromLonLat([lng, lat]))),
  );
  const areaSqm = Math.abs(getArea(projected));
  addForm.value = {
    dkbm: "",
    dkmc: "",
    scmjText: areaSqm > 0 ? areaSqm.toFixed(1) : "",
    areaMuText: areaSqm > 0 ? `${(areaSqm / SQM_PER_MU).toFixed(2)} 亩` : "",
    scmjEditable: false,
    dklb: "",
    dklbLabel: "",
    dldj: "",
    dldjLabel: "",
    tdyt: "",
    tdytLabel: "",
    cbfmc: task.cbfmc,
  };
  addFormVisible.value = true;
  try {
    const { data } = await generateNextSurveyParcelCode(task.batchId, task.contractorUid);
    const code = data?.data?.dkbm || data?.data?.nextCode || data?.data?.code;
    if (code) {
      addForm.value.dkbm = code;
    }
  } catch (_error) {
    // 取编码失败不阻塞，用户可手填
  }
}

async function onAddParcelSubmit() {
  const task = addParcelTask.value;
  if (!task || !draftGeometry) return;
  const scmj = Number(addForm.value.scmjText);
  if (!(scmj > 0)) {
    showToast("实测面积必须大于 0");
    return;
  }
  saving.value = true;
  try {
    // 先校验（面积 + 压盖），有压盖就停在这里给用户看
    const { data: validateData } = await validateSurveyParcelGeometry(task.batchId, task.contractorUid, {
      geometry: draftGeometry,
      geometrySourceSrid: 4326,
      localParcels: [],
    });
    const validate = validateData?.data || {};
    if (validate.valid === false || (validate.overlaps || []).length) {
      const overlapText = (validate.overlaps || [])
        .slice(0, 3)
        .map((item) => `${item.dkmc || item.dkbm}(${item.cbfmc || item.cbfbm || "?"})`)
        .join("、");
      showToast(`与已有地块压盖：${overlapText || "校验未通过"}`);
      return;
    }
    await persistSurveyPendingOperation(task.batchId, task.contractorUid, {
      type: "add_parcel",
      payload: {
        dkbm: addForm.value.dkbm.trim(),
        dkmc: addForm.value.dkmc.trim(),
        dklb: addForm.value.dklb,
        dldj: addForm.value.dldj,
        tdyt: addForm.value.tdyt,
        scmj,
        geometry: draftGeometry,
        geometrySourceSrid: 4326,
        reason: "移动端现场新增",
      },
    });
    showToast(`地块 ${addForm.value.dkbm} 已保存`);
    highlightGeometry(draftGeometry);
    addFormVisible.value = false;
    stopAddParcelDraw();
  } catch (error) {
    const detail = error?.response?.data?.detail;
    showToast(detail || "保存失败，请重试");
  } finally {
    saving.value = false;
  }
}

// ---- 初始化 ----
async function initMap() {
  let mapCenter = null;
  try {
    const { data } = await fetchMapConfig();
    mapCenter = data?.data?.mapCenter || null;
  } catch (_error) {
    // 地图中心取不到时用默认值兜底
  }

  await loadBasemaps();

  mapRef.value = new OlMap({
    target: mapEl.value,
    // ⛔ 关闭默认缩放/署名控件，交互全走自绘按钮（参考农地通布局）
    controls: [new ScaleLine({ target: scaleRef.value, units: "metric" })],
    view: new View({
      center: fromLonLat(Array.isArray(mapCenter) ? mapCenter : [120.12345, 30.6789]),
      zoom: 15,
      minZoom: 5,
      maxZoom: 19,
    }),
  });

  const defaultBasemap = basemapRows.value.find((item) => item.isDefault) || basemapRows.value[0];
  if (defaultBasemap) {
    await applyBasemap(defaultBasemap.key);
  }

  await loadOperationalLayers();

  mapRef.value.on("singleclick", async (event) => {
    if (activeTool.value) return; // 绘制/测量模式下不触发点选查权属
    identifyLoading.value = true;
    try {
      const hit = await identifyParcelAt(mapRef.value, operationalLayers, event.coordinate);
      if (hit) {
        await loadParcelDetail(hit.dkbm, null);
      } else {
        clearSelection();
      }
    } finally {
      identifyLoading.value = false;
    }
  });

  mapRef.value.on("pointermove", (event) => {
    const [lng, lat] = toLonLat(event.coordinate);
    coordText.value = `${lng.toFixed(6)}, ${lat.toFixed(6)}`;
  });
}

function onSheetClosed() {
  highlightLayer?.getSource()?.clear();
}

// ---- 深链勾绘意图（2026-11-30）：从「地块与勾绘」页带挂接户跳入 ----
// query: addParcel=1&batchId&contractorUid。消费后立即 replace 清 query ——
// 本页在 keep-alive 名单里，不清的话 onActivated（含首挂载后的那次）会重复触发。
const route = useRoute();
const router = useRouter();

function consumeDrawIntent() {
  const query = route.query || {};
  if (query.addParcel !== "1") return;
  const batchId = String(query.batchId || "");
  const contractorUid = String(query.contractorUid || "");
  router.replace({ name: "mobile-map" });
  if (!batchId || !contractorUid) return;
  presetAddParcel(batchId, contractorUid);
}

/** 预置挂接户并直接进入十字标勾绘（免手选批次/户）。
 *  户名仅用于表单展示，取不到不阻塞；落库时后端仍按任务写权限全量校验。 */
async function presetAddParcel(batchId, contractorUid) {
  addParcelTask.value = { batchId, contractorUid, cbfmc: "" };
  try {
    const { data } = await fetchSurveyResult(batchId, contractorUid);
    addParcelTask.value.cbfmc = data?.data?.name || "";
  } catch (_error) {
    // 户名拉取失败不阻塞勾绘
  }
  // 先进入绘制模式（enterDraw 里 clearSelection 会清高亮层），再叠加本户地块参照
  startAddParcelDraw();
  highlightHouseholdParcels(batchId, contractorUid);
}

/** 高亮本户已有地块并 fit，供勾绘时对照位置（与地块页同一条接口，自带权限校验）。 */
async function highlightHouseholdParcels(batchId, contractorUid) {
  if (!mapRef.value) return;
  try {
    const { data } = await fetchSurveyParcels(batchId, contractorUid, { page: 1, page_size: 200 });
    const items = data?.data?.items || [];
    const source = ensureHighlightLayer().getSource();
    const format = new GeoJSON();
    const projection = mapRef.value.getView().getProjection();
    let extent = null;
    for (const item of items) {
      if (!item?.geometry) continue;
      try {
        const feature = format.readFeature(item.geometry, {
          dataProjection: "EPSG:4326",
          featureProjection: projection,
        });
        source.addFeature(feature);
        const box = feature.getGeometry()?.getExtent();
        if (box && box.every(Number.isFinite)) {
          extent = extent
            ? [Math.min(extent[0], box[0]), Math.min(extent[1], box[1]), Math.max(extent[2], box[2]), Math.max(extent[3], box[3])]
            : box;
        }
      } catch (_error) {
        // 单条图形损坏不影响其余地块展示
      }
    }
    if (extent) {
      mapRef.value.getView().fit(extent, { padding: [80, 40, 300, 40], maxZoom: 18, duration: 400 });
    }
  } catch (_error) {
    // 参照高亮失败不阻塞勾绘
  }
}

onMounted(async () => {
  await initMap();
  consumeDrawIntent();
});
onActivated(consumeDrawIntent);
</script>

<style scoped>
.m-map {
  /* 全屏：顶部吃满（状态栏沉浸），底部给 tabbar 留 50px —— 无导航栏、无滚动条 */
  position: fixed;
  top: 0;
  right: 0;
  left: 0;
  bottom: 50px;
  overflow: hidden;
  background: #eef1f5;
}

.m-map__canvas {
  position: absolute;
  inset: 0;
}

/* 十字标（绘制模式） */
.m-map__crosshair {
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  z-index: 6;
  pointer-events: none;
}

.m-map__cross-line {
  stroke: #1989fa;
  stroke-width: 1.2;
  stroke-dasharray: 4 4;
  opacity: 0.9;
}

/* 悬浮按钮：无外框纯图标（投影保证在底图上可见） */
.m-map__tools {
  position: absolute;
  z-index: 10;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.m-map__tools--left {
  top: calc(10px + env(safe-area-inset-top));
  left: 12px;
}

.m-map__tools--right {
  top: calc(10px + env(safe-area-inset-top));
  right: 12px;
  align-items: flex-end;
}

.m-map__tools--zoom {
  right: 12px;
  bottom: 20px;
}

.m-map__btn {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 44px;
  height: 44px;
  padding: 0;
  color: #fff;
  background: transparent;
  border: none;
  filter: drop-shadow(0 1px 3px rgba(0, 0, 0, 0.6));
}

.m-map__btn .van-icon {
  font-size: 24px;
}

.m-map__icon {
  width: 24px;
  height: 24px;
}

.m-map__btn--active {
  color: #1989fa;
  filter: drop-shadow(0 1px 3px rgba(0, 0, 0, 0.6)) drop-shadow(0 0 1px rgba(255, 255, 255, 0.8));
}

/* 绘制操作条：撤回 / 加点 / 完成（参考农地通配色：蓝 / 橙 / 绿） */
.m-map__drawbar {
  position: absolute;
  left: 50%;
  bottom: 14px;
  transform: translateX(-50%);
  z-index: 12;
  display: flex;
  align-items: center;
  gap: 22px;
}

.m-map__circle {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 44px;
  height: 44px;
  border: none;
  border-radius: 50%;
  box-shadow: 0 2px 10px rgba(0, 0, 0, 0.25);
}

.m-map__circle--undo {
  color: #fff;
  background: #1989fa;
}

.m-map__circle--done {
  color: #fff;
  background: #07c160;
}

/* 加点：农地通式橙色大圆 + 内环 */
.m-map__circle--add {
  width: 56px;
  height: 56px;
  background: #ff976a;
}

.m-map__ring {
  width: 26px;
  height: 26px;
  border: 4px solid rgba(255, 255, 255, 0.85);
  border-radius: 50%;
}

.m-map__status {
  position: absolute;
  left: 12px;
  bottom: 14px;
  z-index: 10;
  max-width: 42%;
}

.m-map__coord {
  margin-bottom: 4px;
  padding: 3px 8px;
  font-size: 11px;
  color: #fff;
  background: rgba(0, 0, 0, 0.55);
  border-radius: 4px;
  font-variant-numeric: tabular-nums;
}

/* ScaleLine 控件样式（渲染进 .m-map__scale） */
.m-map__scale :deep(.ol-scale-line) {
  background: rgba(0, 0, 0, 0.55);
  border-radius: 4px;
  padding: 2px 6px;
}

.m-map__scale :deep(.ol-scale-line-inner) {
  color: #fff;
  font-size: 11px;
}

.m-map__measure {
  position: absolute;
  top: calc(10px + env(safe-area-inset-top));
  left: 50%;
  transform: translateX(-50%);
  z-index: 10;
  display: flex;
  align-items: center;
  gap: 10px;
  max-width: 70%;
  padding: 6px 12px;
  font-size: 13px;
  color: #323233;
  background: rgba(255, 255, 255, 0.96);
  border-radius: 999px;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.15);
}

.m-map__measure span {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.m-map__loading {
  position: absolute;
  top: calc(56px + env(safe-area-inset-top));
  left: 50%;
  transform: translateX(-50%);
  z-index: 10;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 14px;
  background: rgba(255, 255, 255, 0.92);
  border-radius: 999px;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.12);
}

.m-map__sheet {
  padding-top: 8px;
}

.m-map__sheet-head {
  padding: 6px 20px 8px;
}

.m-map__sheet-title {
  font-size: 16px;
  font-weight: 600;
  color: #323233;
}

.m-map__sheet-code {
  margin-top: 2px;
  font-size: 12px;
  color: #969799;
}

/* 挂接户选择 */
.m-map__picker {
  display: flex;
  flex-direction: column;
  max-height: 70vh;
}

.m-map__picker-head {
  flex-shrink: 0;
  padding: 14px 20px 6px;
  font-size: 15px;
  font-weight: 600;
  color: #323233;
}

/* 标题下方两行固定控件（批次/搜索）：⛔ 容器超限时 flex 默认会压缩它们，
   导致批次行被截一半 —— 显式禁止收缩，让列表区自己滚动 */
.m-map__picker-fixed {
  flex-shrink: 0;
}

.m-map__picker-search {
  padding: 2px 8px;
}

.m-map__picker-list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding-bottom: calc(12px + env(safe-area-inset-bottom));
}

.m-map__picker-loading {
  display: flex;
  justify-content: center;
  padding: 20px;
}

/* 新增地块表单 */
.m-map__addform {
  padding-top: 10px;
  padding-bottom: calc(16px + env(safe-area-inset-bottom));
}

.m-map__addform-title {
  padding: 4px 20px 8px;
  font-size: 15px;
  font-weight: 600;
  color: #323233;
}

.m-map__addform-foot {
  display: flex;
  gap: 12px;
  padding: 14px 16px 0;
}

/* ---- 叠加TIF影像弹层 ---- */
.m-map__tif {
  display: flex;
  flex-direction: column;
  padding: 8px 16px calc(16px + env(safe-area-inset-bottom));
}

.m-map__tif-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  /* 右侧留出 van-popup 关闭按钮（top/right 16px）的位置，避免与「刷新」相撞 */
  padding: 4px 30px 12px 0;
}

.m-map__tif-title {
  font-size: 16px;
  font-weight: 600;
  color: #323233;
}

.m-map__tif-actions {
  display: flex;
  gap: 8px;
  flex-shrink: 0;
}

.m-map__tif-list {
  flex: 1;
  min-height: 0;
  max-height: 42vh;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.m-map__tif-card {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  background: #f7f8fa;
  border-radius: 8px;
}

.m-map__tif-info {
  flex: 1;
  min-width: 0;
}

.m-map__tif-name {
  font-size: 13px;
  color: #323233;
  line-height: 1.4;
  word-break: break-all;
  overflow: hidden;
  text-overflow: ellipsis;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
}

.m-map__tif-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 6px;
  font-size: 11px;
  color: #969799;
}

.m-map__tif-tag {
  padding: 1px 6px;
  font-size: 10px;
  line-height: 1.6;
  color: #1989fa;
  background: #e8f3ff;
  border-radius: 4px;
}

.m-map__tif-tag--warn {
  color: #ee8d26;
  background: #fff7f0;
}

.m-map__tif-ops {
  display: flex;
  gap: 8px;
  flex-shrink: 0;
}

.m-map__tif-empty {
  padding: 24px 12px;
  font-size: 12px;
  color: #969799;
  line-height: 1.6;
  text-align: center;
  background: #f7f8fa;
  border-radius: 8px;
}

.m-map__tif-section {
  margin: 12px 0 8px;
  font-size: 13px;
  font-weight: 600;
  color: #646566;
}

.m-map__tif-hint {
  margin-top: 10px;
  font-size: 11px;
  color: #c8c9cc;
  line-height: 1.5;
}
</style>