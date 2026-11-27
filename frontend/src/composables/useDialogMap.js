import { computed, ref, shallowRef } from "vue";
import "ol/ol.css";
import OlMap from "ol/Map";
import View from "ol/View";
import TileLayer from "ol/layer/Tile";
import VectorLayer from "ol/layer/Vector";
import GeoJSON from "ol/format/GeoJSON";
import { OSM, Vector as VectorSource, XYZ, TileWMS } from "ol/source";
import WMTS, { optionsFromCapabilities } from "ol/source/WMTS";
import WMTSTileGrid from "ol/tilegrid/WMTS";
import { get as getProjection } from "ol/proj";
import { Fill, Stroke, Style } from "ol/style";

import { fetchMapLayers } from "../api/mapLayer";
import { basemapConfigs } from "../config/mapLayers";
import { createLocalTifLayer } from "./useGisTifLayer";

const WMTS_CAPABILITIES_URL =
  "/geoserver/erlunyanbao/gwc/service/wmts?service=WMTS&version=1.0.0&request=GetCapabilities";

let cachedWmtsCapabilities = null;

async function fetchWmtsCapabilities() {
  if (cachedWmtsCapabilities) return cachedWmtsCapabilities;
  try {
    const resp = await fetch(WMTS_CAPABILITIES_URL);
    if (!resp.ok) return null;
    cachedWmtsCapabilities = await resp.text();
    return cachedWmtsCapabilities;
  } catch {
    return null;
  }
}

function buildDefaultEpsg4326TileGrid() {
  const resolutions = Array.from({ length: 22 }, (_, i) => 0.703125 / Math.pow(2, i));
  const matrixIds = Array.from({ length: 22 }, (_, i) => `EPSG:4326:${i}`);
  return new WMTSTileGrid({
    origin: [-180, 90],
    resolutions,
    matrixIds,
  });
}

async function createSurveyDkResultLayer() {
  const projection = getProjection("EPSG:4326");
  const wmtsUrl =
    // ⛔ 不带 style= 参数：空 style 会覆盖 GetCapabilities 解析出的全限定名
    // style（erlunyanbao:survey_dk_result），GWC 直接 400，整层瓦片空白。
    // 与 config/mapLayers.js 主地图的 WMTS URL 保持一致。
    "/geoserver/erlunyanbao/gwc/service/wmts?layer=erlunyanbao:survey_dk_result&tilematrixset=EPSG:4326&Service=WMTS&Request=GetTile&Version=1.0.0&Format=image/png";
  const wmsUrl =
    "/geoserver/erlunyanbao/wms?service=WMS&version=1.1.1&request=GetMap&layers=erlunyanbao:survey_dk_result&styles=survey_dk_result&format=image/png&transparent=true";

  let wmtsSource;
  const capabilities = await fetchWmtsCapabilities();
  if (capabilities) {
    try {
      const parser = new DOMParser();
      const xml = parser.parseFromString(capabilities, "text/xml");
      if (!xml.querySelector("parsererror")) {
        const opts = optionsFromCapabilities(xml, {
          layer: "erlunyanbao:survey_dk_result",
          matrixSet: "EPSG:4326",
          requestEncoding: "KVP",
        });
        if (opts) {
          opts.url = wmtsUrl;
          opts.crossOrigin = "anonymous";
          wmtsSource = new WMTS(opts);
        }
      }
    } catch (e) {
      console.warn("Failed to parse WMTS capabilities, using default tile grid:", e);
    }
  }

  if (!wmtsSource) {
    wmtsSource = new WMTS({
      url: wmtsUrl,
      layer: "erlunyanbao:survey_dk_result",
      matrixSet: "EPSG:4326",
      format: "image/png",
      projection,
      requestEncoding: "KVP",
      tileGrid: buildDefaultEpsg4326TileGrid(),
      crossOrigin: "anonymous",
    });
  }

  const wmtsLayer = new TileLayer({
    source: wmtsSource,
    minZoom: 0,
    maxZoom: 15,
    visible: true,
  });

  const wmsLayer = new TileLayer({
    source: new TileWMS({
      url: wmsUrl,
      params: {
        LAYERS: "erlunyanbao:survey_dk_result",
        FORMAT: "image/png",
        TRANSPARENT: true,
      },
      projection,
      crossOrigin: "anonymous",
    }),
    minZoom: 16,
    maxZoom: 19,
    visible: true,
  });

  return [wmtsLayer, wmsLayer];
}

function createBasemapLayer(config) {
  const sc = config.serviceConfigs?.find((item) => item.enabled !== false) || config.serviceConfigs?.[0];
  if (!sc) return null;
  if (sc.serviceType === "OSM") {
    return new TileLayer({ source: new OSM() });
  }
  return new TileLayer({
    source: new XYZ({ url: sc.serviceUrl, crossOrigin: "anonymous" }),
  });
}

function normalizeLayer(item) {
  const rawServiceConfigs =
    item.serviceConfigs?.length
      ? item.serviceConfigs
      : item.layerType && item.serviceUrl
        ? [
            {
              serviceType: item.layerType,
              serviceUrl: item.serviceUrl,
              projection: item.projection,
              minZoom: 0,
              maxZoom: 24,
              enabled: true,
            },
          ]
        : [];
  if (!rawServiceConfigs.length) {
    return null;
  }
  const serviceConfigs = rawServiceConfigs.map((service) => ({
    serviceType: String(service.serviceType ?? service.layerType ?? item.layerType ?? "XYZ").toUpperCase(),
    serviceUrl: service.serviceUrl ?? service.service_url ?? item.serviceUrl ?? item.service_url ?? "",
    projection: service.projection ?? item.projection ?? "EPSG:3857",
    minZoom: Number(service.minZoom ?? service.min_zoom ?? 0),
    maxZoom: Number(service.maxZoom ?? service.max_zoom ?? 24),
    enabled: service.enabled ?? true,
  }));
  const primaryConfig = serviceConfigs.find((service) => service.enabled !== false) || serviceConfigs[0];
  return {
    id: item.id ?? item.key,
    key: item.key,
    name: item.name,
    category: item.category,
    layerType: primaryConfig.serviceType,
    serviceUrl: primaryConfig.serviceUrl,
    projection: primaryConfig.projection,
    defaultVisible: item.defaultVisible ?? item.default_visible ?? false,
    isDefault: item.isDefault ?? item.is_default ?? false,
    sortOrder: item.sortOrder ?? item.sort_order ?? 0,
    enabled: item.enabled ?? true,
    serviceConfigs,
  };
}

export function useDialogMap(targetRef) {
  const mapRef = shallowRef(null);
  const mapReady = ref(false);
  const activeBasemap = ref("image");
  const basemapRows = ref(basemapConfigs.map(normalizeLayer).filter(Boolean));
  const parcelSource = new VectorSource();
  const selectedParcelDkbm = ref(null);

  const basemapOptions = computed(() =>
    basemapRows.value.map((b) => ({
      label: b.name,
      value: b.key,
    })),
  );

  const basemapLayers = new Map();
  let dkLayers = [];
  let parcelLayer = null;
  let initPromise = null;

  async function loadBasemapConfigs() {
    try {
      const { data } = await fetchMapLayers({ category: "basemap", enabledOnly: true });
      const rows = (data.data || []).map(normalizeLayer).filter(Boolean).sort((a, b) => a.sortOrder - b.sortOrder);
      if (rows.length) {
        basemapRows.value = rows;
      }
    } catch (e) {
      console.warn("Failed to load configured basemaps, using fallback basemaps:", e);
    }
    const defaultBasemap = basemapRows.value.find((item) => item.isDefault) || basemapRows.value[0];
    if (defaultBasemap) {
      activeBasemap.value = defaultBasemap.key;
    }
  }

  async function initMap() {
    if (mapRef.value) return;
    if (initPromise) return initPromise;

    initPromise = initializeMap();
    try {
      await initPromise;
    } finally {
      initPromise = null;
    }
  }

  async function initializeMap() {

    await loadBasemapConfigs();

    const activeConfig = basemapRows.value.find((c) => c.key === activeBasemap.value) || basemapRows.value[0];
    if (activeConfig) {
      const layer = createBasemapLayer(activeConfig);
      if (layer) {
        layer.setZIndex(0);
        basemapLayers.set(activeConfig.key, layer);
      }
    }

    try {
      dkLayers = await createSurveyDkResultLayer();
    } catch (e) {
      console.warn("Failed to create survey_dk_result layer:", e);
      dkLayers = [];
    }
    // 显式 zIndex 分层：底图 0 < 地块瓦片 10 < 本地TIF 20 < 矢量 30，
    // 切换底图 / 动态加层都不会把上层盖住。
    dkLayers.forEach((layer) => layer.setZIndex(10));

    parcelLayer = new VectorLayer({
      source: parcelSource,
      zIndex: 30,
      style: (feature) => {
        const isSelected = feature.get("dkbm") === selectedParcelDkbm.value;
        const isHistorical = ["removed", "split_source"].includes(feature.get("resultStatus"));
        if (isHistorical) {
          return new Style({
            fill: new Fill({ color: "rgba(100, 116, 139, 0.06)" }),
            stroke: new Stroke({
              color: isSelected ? "#dc2626" : "#64748b",
              width: isSelected ? 3 : 2,
              lineDash: [8, 6],
            }),
          });
        }
        if (isSelected) {
          return new Style({
            fill: new Fill({ color: "rgba(255, 255, 0, 0.4)" }),
            stroke: new Stroke({ color: "#ff0000", width: 4 }),
          });
        }
        return new Style({
          fill: new Fill({ color: "rgba(255, 165, 0, 0.25)" }),
          stroke: new Stroke({ color: "#ff6600", width: 2 }),
        });
      },
      visible: true,
    });

    const layers = [...basemapLayers.values(), ...dkLayers, parcelLayer];

    mapRef.value = new OlMap({
      target: targetRef.value,
      layers,
      view: new View({
        center: [13350000, 3500000],
        zoom: 5,
        minZoom: 5,
        maxZoom: 19,
      }),
    });

    mapReady.value = true;
  }

  function switchBasemap(key) {
    activeBasemap.value = key;
    if (!mapRef.value) return;
    basemapLayers.forEach((layer) => {
      mapRef.value.removeLayer(layer);
    });
    let newLayer = basemapLayers.get(key);
    if (!newLayer) {
      const config = basemapRows.value.find((c) => c.key === key);
      if (config) {
        newLayer = createBasemapLayer(config);
        if (newLayer) {
          newLayer.setZIndex(0);
          basemapLayers.set(key, newLayer);
        }
      }
    }
    if (newLayer) {
      mapRef.value.addLayer(newLayer);
    }
  }

  function loadParcels(parcelDataList) {
    parcelSource.clear();
    clearSelection();
    if (!parcelDataList?.length) return;

    const geoJsonFormat = new GeoJSON();
    for (const item of parcelDataList) {
      if (!item.geometry) continue;
      try {
        const feature = geoJsonFormat.readFeature(item.geometry, {
          dataProjection: "EPSG:4326",
          featureProjection: "EPSG:3857",
        });
        feature.set("dkbm", item.dkbm);
        feature.set("dkmc", item.dkmc);
        feature.set("scmj", item.scmj);
        feature.set("htmj", item.htmj);
        feature.set("resultStatus", item.resultStatus);
        feature.set("changeType", item.changeType);
        feature.set("changeReason", item.changeReason);
        parcelSource.addFeature(feature);
      } catch (e) {
        console.warn("Failed to parse geometry for parcel", item.dkbm, e);
      }
    }
  }

  function fitToParcels() {
    const extent = parcelSource.getExtent();
    if (!extent || extent[0] === Infinity) return;
    mapRef.value?.getView().fit(extent, {
      padding: [40, 40, 40, 40],
      // Initial fitting should jump directly to the target resolution. An
      // animated fit causes tile sources to request intermediate zoom levels.
      duration: 0,
      maxZoom: 18,
    });
  }

  function focusParcel(dkbm) {
    const feature = parcelSource.getFeatures().find((f) => f.get("dkbm") === dkbm);
    if (!feature) return;
    selectedParcelDkbm.value = dkbm;
    parcelLayer?.changed();
    const extent = feature.getGeometry().getExtent();
    mapRef.value?.getView().fit(extent, {
      padding: [60, 60, 60, 60],
      duration: 300,
      maxZoom: 18,
    });
  }

  function clearSelection() {
    selectedParcelDkbm.value = null;
    parcelLayer?.changed();
  }

  function updateMapSize() {
    mapRef.value?.updateSize();
  }

  // ---- 本地 TIF 叠加（WebGLTile，纯客户端解析，见 useGisTifLayer.js）----
  // 图层 zIndex 20：压在底图/地块瓦片之上、矢量与绘制草图之下，
  // 保证"依据影像绘制地块"时地块线始终可见。
  const tifLayers = ref([]);
  let tifSeq = 0;

  function findTifLayerOnMap(id) {
    return mapRef.value?.getLayers().getArray().find((l) => l.get("tifId") === id) || null;
  }

  /**
   * 叠加 TIF 影像：本地 File/Blob 或服务器 URL（/api/v1/tif-imagery/{id}/file）。
   * @returns {Promise<{id: number, name: string, epsg: string, hasOverviews: boolean|null, visible: boolean, extent: number[]}>}
   *          extent 为 EPSG:3857 坐标（供视图定位），失败时抛错（含可读 message）。
   */
  async function addTif(fileOrUrl, name) {
    if (!mapRef.value) throw new Error("地图尚未初始化，无法叠加 TIF。");
    const { layer, extent, sourceProjectionCode, fileName, hasOverviews } = await createLocalTifLayer(fileOrUrl, {
      viewProjectionCode: "EPSG:3857",
      name,
    });
    const id = ++tifSeq;
    layer.set("tifId", id);
    layer.setZIndex(20);
    mapRef.value.addLayer(layer);
    const meta = { id, name: fileName, epsg: sourceProjectionCode, hasOverviews, visible: true, extent };
    tifLayers.value = [...tifLayers.value, meta];
    return meta;
  }

  function removeLocalTif(id) {
    const layer = findTifLayerOnMap(id);
    if (layer && mapRef.value) {
      mapRef.value.removeLayer(layer);
      layer.getSource()?.dispose?.();
    }
    tifLayers.value = tifLayers.value.filter((t) => t.id !== id);
  }

  function toggleLocalTif(id, visible) {
    const layer = findTifLayerOnMap(id);
    layer?.setVisible(visible);
    const meta = tifLayers.value.find((t) => t.id === id);
    if (meta) meta.visible = visible;
  }

  function destroyMap() {
    if (mapRef.value) {
      for (const layer of mapRef.value.getLayers().getArray()) {
        if (layer.get("tifId")) layer.getSource()?.dispose?.();
      }
      mapRef.value.setTarget(undefined);
      mapRef.value = null;
    }
    tifLayers.value = [];
    basemapLayers.clear();
    dkLayers = [];
    parcelLayer = null;
    parcelSource.clear();
    mapReady.value = false;
  }

  return {
    mapRef,
    mapReady,
    activeBasemap,
    basemapOptions,
    selectedParcelDkbm,
    parcelSource,
    initMap,
    switchBasemap,
    loadParcels,
    fitToParcels,
    focusParcel,
    clearSelection,
    updateMapSize,
    destroyMap,
    tifLayers,
    addTif,
    removeLocalTif,
    toggleLocalTif,
  };
}
