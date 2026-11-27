/**
 * 移动端地块点选（WMS GetFeatureInfo）。
 *
 * 与 PC 端 GisView.vue 的 buildWmsFeatureInfoUrl / fetchWmsFeatureInfo 保持
 * **同源口径**：只对 key 为 survey_dk_result 的 WMS 子图层发 GFI 请求，
 * 从返回要素属性里提取 dkbm，再由页面调用 `GET /gis/parcels/{dkbm}` 取详情
 * （详情接口自带数据权限过滤，越权时后端 403，前端只提示不展示）。
 *
 * 改动 GFI 口径时两边要同步（PC：GisView.vue 的 fetchWmsFeatureInfo）。
 */
import { getWmsLayerName, parseServiceUrl } from "../../composables/useGisLayerFactory";

/** dkbm 在 GFI 返回属性里的可能键名，与 PC 端一致。 */
const DKBM_KEYS = ["dkbm", "DKBM", "source_dkbm", "SOURCE_DKBM", "地块代码"];

export function extractDkbm(properties) {
  if (!properties) {
    return "";
  }
  for (const key of DKBM_KEYS) {
    const value = properties[key];
    if (value !== undefined && value !== null && String(value).trim() !== "") {
      return String(value).trim();
    }
  }
  return "";
}

/**
 * 构造 WMS GetFeatureInfo URL。
 * layerInstance 须为 createOperationalLayersForRow 产出的图层
 * （带 serviceConfig / serviceType / parentKey 元数据）。
 */
export function buildFeatureInfoUrl(map, layerInstance, coordinate) {
  const view = map?.getView();
  const size = map?.getSize();
  if (!map || !view || !size) {
    return "";
  }

  const source = layerInstance?.getSource?.();
  const sourceParams = source?.getParams?.() || {};
  const serviceConfig = layerInstance.get("serviceConfig") || {};
  const parsed = parseServiceUrl(
    serviceConfig.serviceUrl || source?.getUrls?.()?.[0] || source?.getUrl?.() || "",
  );
  const params = { ...parsed.params, ...sourceParams };
  const version = params.VERSION || "1.1.1";
  const layerName = params.LAYERS || params.LAYER || getWmsLayerName(serviceConfig);
  if (!parsed.baseUrl || !layerName) {
    return "";
  }

  const pixel = map.getPixelFromCoordinate(coordinate);
  const width = Math.round(size[0]);
  const height = Math.round(size[1]);
  const extent = view.calculateExtent(size);
  const projectionCode = view.getProjection().getCode();
  const isV13 = version === "1.3.0";
  const requestParams = new URLSearchParams({
    SERVICE: "WMS",
    VERSION: version,
    REQUEST: "GetFeatureInfo",
    FORMAT: params.FORMAT || "image/png",
    TRANSPARENT: "true",
    LAYERS: layerName,
    QUERY_LAYERS: layerName,
    STYLES: params.STYLES || "",
    INFO_FORMAT: "application/json",
    FEATURE_COUNT: "10",
    WIDTH: String(width),
    HEIGHT: String(height),
    BBOX: extent.join(","),
  });

  requestParams.set(isV13 ? "CRS" : "SRS", projectionCode);
  requestParams.set(isV13 ? "I" : "X", String(Math.round(pixel[0])));
  requestParams.set(isV13 ? "J" : "Y", String(Math.round(pixel[1])));

  return `${parsed.baseUrl}?${requestParams.toString()}`;
}

/**
 * 在坐标处点选地块。operationalLayers 为页面维护的图层实例数组。
 * 命中返回 { dkbm, properties }，未命中返回 null。
 */
export async function identifyParcelAt(map, operationalLayers, coordinate) {
  for (const layer of operationalLayers) {
    if (layer.get("serviceType") !== "WMS") continue;
    if (layer.get("parentKey") !== "survey_dk_result") continue;
    if (!layer.getVisible()) continue;
    const url = buildFeatureInfoUrl(map, layer, coordinate);
    if (!url) continue;
    try {
      const response = await fetch(url);
      const data = await response.json();
      const feature = data?.features?.[0];
      if (!feature) continue;
      const dkbm = extractDkbm(feature.properties);
      if (!dkbm) continue;
      return { dkbm, properties: feature.properties || {} };
    } catch (_error) {
      continue;
    }
  }
  return null;
}
