/**
 * 本地 TIF/GeoTIFF 叠加图层 composable。
 *
 * 纯客户端方案：用 ol/source/GeoTIFF（内部 geotiff.js）直接读取用户选择的
 * 本地 .tif 文件（blob），在浏览器内解析并叠加到 OpenLayers 底图之上，
 * 不经过 GeoServer，也不上传后端。
 *
 * 投影说明：
 * - 二调/延包数据常用 CGCS2000 高斯克吕格投影（EPSG:4513~4554，3 度带），
 *   OpenLayers 内置投影表不认识这些带号，必须在创建图层前用 proj4 注册。
 * - 注册是幂等的（模块级 flag），多次加载只注册一次。
 * - 视图若为其他 CRS（如 6 度带 EPSG:4471 起），可按同样模式扩展 defs。
 */
import proj4 from "proj4";
import { register } from "ol/proj/proj4";
import GeoTIFF from "ol/source/GeoTIFF";
import WebGLTile from "ol/layer/WebGLTile";
import { get as getProjection, transformExtent } from "ol/proj";
import { fromBlob, fromUrl } from "geotiff";

let projRegistered = false;

function ensureProjRegistered() {
  if (projRegistered) return;

  // CGCS2000 地理坐标系（EPSG:4490）
  proj4.defs("EPSG:4490", "+proj=longlat +ellps=GRS80 +no_defs");

  // CGCS2000 / 3 度带高斯克吕格（带号分带，EPSG:4513~4533，zone 25~45）
  // 中央经线 = 3 * zone，东偏 = zone * 1000000 + 500000（如 EPSG:4527 = zone 39 / 117E / x0=39500000）
  for (let zone = 25; zone <= 45; zone++) {
    proj4.defs(
      `EPSG:${4513 + zone - 25}`,
      `+proj=tmerc +lat_0=0 +lon_0=${zone * 3} +k=1 +x_0=${zone * 1000000 + 500000} +y_0=0 +ellps=GRS80 +units=m +no_defs`,
    );
  }

  // CGCS2000 / 3 度带高斯克吕格（中央经线分带，EPSG:4534~4554，CM 75E~135E），东偏 500000
  for (let i = 0; i <= 20; i++) {
    proj4.defs(
      `EPSG:${4534 + i}`,
      `+proj=tmerc +lat_0=0 +lon_0=${75 + i * 3} +k=1 +x_0=500000 +y_0=0 +ellps=GRS80 +units=m +no_defs`,
    );
  }

  register(proj4);
  projRegistered = true;
}

/**
 * 检测 TIF 是否带**内嵌**金字塔（浏览器 geotiff.js 只认 tif 内部的 IFD 金字塔；
 * GDAL 外挂 .ovr / .aux.xml 浏览器读不到，等同无金字塔）。
 * @returns {Promise<boolean|null>} true=有内嵌金字塔 / false=无 / null=检测失败（不确定）
 */
export async function detectEmbeddedOverviews(fileOrUrl) {
  try {
    const tiff = typeof fileOrUrl === "string" ? await fromUrl(fileOrUrl) : await fromBlob(fileOrUrl);
    return (await tiff.getImageCount()) > 1;
  } catch (error) {
    console.warn("金字塔检测失败:", error);
    return null;
  }
}

/**
 * 创建 GeoTIFF 图层，来源可以是本地 File/Blob 或服务器 URL。
 *
 * @param {File|Blob|string} fileOrUrl 用户选择的本地文件，或影像文件 URL
 *        （服务器影像走 URL + HTTP Range，浏览器只拉取当前视口的数据块）
 * @param {object} [options]
 * @param {string} [options.viewProjectionCode="EPSG:3857"] 地图视图投影，
 *        extent 会转换到该投影供 view.fit 使用
 * @param {boolean} [options.convertToRGB=true] 多波段影像（如 4 波段航拍）
 *        自动取前 3 波段渲染为 RGB
 * @param {string} [options.name] 显示名（URL 方式时必须给，否则用 URL 末段）
 * @returns {Promise<{layer: WebGLTile, extent: number[], sourceProjectionCode: string, fileName: string, hasOverviews: boolean|null}>}
 *          extent 已转换到 viewProjectionCode。图层用 WebGLTile（GeoTIFF 源产出
 *          typed-array 瓦片，canvas TileLayer 渲染器不支持，官方示例同样配 WebGLTile）。
 *          hasOverviews 为 false 时 UI 应提示先用控制中心「TIF 金字塔转换」处理。
 */
export async function createLocalTifLayer(fileOrUrl, { viewProjectionCode = "EPSG:3857", convertToRGB = true, name } = {}) {
  ensureProjRegistered();

  const isUrl = typeof fileOrUrl === "string";
  const display = name ?? (isUrl ? decodeURIComponent(fileOrUrl.split("/").pop() || "server.tif") : fileOrUrl?.name) ?? "imagery.tif";

  const source = new GeoTIFF({
    sources: [isUrl ? { url: fileOrUrl } : { blob: fileOrUrl }],
    convertToRGB,
    crossOrigin: "anonymous",
  });
  const layer = new WebGLTile({
    source,
    visible: true,
  });
  layer.set("isLocalTif", true);
  layer.set("title", display);

  let sourceView;
  try {
    sourceView = await source.getView();
  } catch (error) {
    console.error("TIF 解析失败:", error);
    throw new Error(`无法解析 TIF 文件「${display}」：${error?.message || "文件损坏、缺少地理信息或服务不可访问。"}`);
  }

  const sourceProjectionCode = sourceView?.projection?.getCode?.() ?? null;
  if (!sourceProjectionCode || !getProjection(sourceProjectionCode)) {
    throw new Error(
      `TIF 的坐标系（${sourceProjectionCode || "未知"}）无法识别，请为该坐标系补充投影定义后再加载。`,
    );
  }

  const extent = sourceView.extent
    ? transformExtent(sourceView.extent, sourceProjectionCode, viewProjectionCode)
    : null;
  const hasOverviews = await detectEmbeddedOverviews(fileOrUrl);

  return {
    layer,
    extent,
    sourceProjectionCode,
    fileName: display,
    hasOverviews,
  };
}
