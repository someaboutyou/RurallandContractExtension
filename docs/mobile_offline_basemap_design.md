# 移动端离线底图技术方案对比（参考农地通 GeoPackage 方案）

> 状态：**待评审选型**。选型后才进入实施。
> 参照物：农地通 APK 将 GDAL + PROJ + OpenCV 打进 so（`libgdalalljni.so` + `geopackage.properties`），
> 支持离线 GeoPackage 底图渲染。我们当前：OpenLayers 10 在 WebView 内跑 WMTS（GeoServer/GWC），**全程在线**。

## 0. 需求边界（先定问题）

- 外业场景：镇/村级区域，范围小（一个乡镇约 100~400 km²）；
- 需要离线的**只是底图与承包地图层的显示**，业务数据仍走在线接口（离线录入不在本方案内）；
- 区域由管理员选择/预打包，不由调查员自己下载全网瓦片。

## 1. 三个候选方案

### 方案 A：GeoPackage（农地通同款）

原生插件读 .gpkg（MBTiles 容器 + GDAL 生态标准），OL 前端通过自定义 TileSource 或直接把 gpkg 转 XYZ 瓦片喂给 OL。

- 优点：OGC 标准、单文件、支持矢量瓦片/要素共存，后续可扩展离线要素；
- 缺点：**必须新写 Capacitor 原生插件**（Java 读 gpkg → 位图过桥），native versionCode +1，
  热更只覆盖 JS，**底图更新必须发 APK 或走下载目录**；GDAL 依赖重（农地通 so 体积 ~几十 MB）。
- 工作量：原生插件 1~2 周 + 数据预处理链。

### 方案 B：预打包瓦片 ZIP（MBTiles/XYZ 目录）+ 前端自定义 TileSource（推荐）

管理员在 PC 端选区域+层级 → 后端用 GWC seed 或直接从 GeoServer WMTS 抓瓦片 → 打成 zip 放 `storage/offline-basemaps/` →
App 检查下载（复用现有 `app-updates` 下载/校验/解压管线，sha256 已有）→ 存到 app 私有目录 →
OL 自定义 `TileSource`（`URL` 指向 `file://` 或 Capacitor `WebviewLocalServer` 可达路径）按 bbox+zoom 区间走本地瓦片，区间外回落在线 WMTS。

- 优点：**零原生代码**（OL 完全在 JS 层消费瓦片图）；复用热更管线的下载/断点/sha256/回滚经验；
  瓦片是我们自己 WMTS 的副本，**坐标系/配准零风险**；
- 缺点：只支持栅格底图（对我们够用）；zip 包体积需控制（一个乡镇 12~17 级影像约 200~600MB，需按 15~17 级裁剪或用矢量底图压缩）。
- 工作量：后端打包接口 + 前端 TileSource + 下载管理，1 周内，**无 APK 重发**。

### 方案 C：OL 运行时瓦片缓存（零打包）

`ol/source` 换成带 IndexedDB/CacheStorage 缓存的 source（如 tile-cache 策略），在线访问过的瓦片落本地。

- 优点：实现最简单，无管理端；
- 缺点：**不可预算**（用户去过的区域才有缓存）、无法预灌、清理策略复杂；外业首日现场网弱时不可用。
- 定位：只适合做兜底增强，不能作为主方案。

## 2. 推荐组合

**主方案 B + 兜底 C**：

1. 后端新增"离线底图包"管理（PC 端 LayerManagementView 加入口）：选区域(行政区划码) + 底图 + zoom 区间 → 打包任务 → zip；
2. App 端「我的 → 离线底图」：列表/下载/删除，进度走既有 updater.js 同款逻辑（sha256 + fflate 解压到 `Documents/offline-basemaps/`）；
3. MobileMapView 构建底图时优先探测本地包命中（bbox + zoom 区间），命中走本地 XYZ source，未命中回落在线；
4. 承包地图层（WMTS survey_dk_result）**同样可打包**（同一管线），这是外业真正要离线看的数据；
5. 兜底 C：在线访问过的瓦片进 CacheStorage（容量受限，LRU 清理），弱网时提升体验。

## 3. 体积预算（关键风险）

| zoom 区间 | 一乡镇影像瓦片量级 | 备注 |
|---|---|---|
| 12~14 | ~20-50MB | 找位导航够用 |
| 15~17 | ~200-500MB | 地块级作业必需 |
| 18+ | 指数增长 | 不建议打包 |

对策：默认 15~17；矢量底图（天地图 vec）比影像省 60%+；按村粒度分包支持增量下载。
GeoServer 侧直接走 GWC seed 后取磁盘瓦片（`runtime` 已有 seed-cache 接口经验，`seedMapLayerCache` 已存在可复用）。

## 4. 不选 A 的理由（再确认）

原生 gpkg 插件的唯一不可替代优势 = 离线矢量要素渲染，而我们**离线场景只看底图+地块影像**，
B 方案零原生成本、复用全部热更管线；等将来要做"离线要素查询/离线录入"再升级 A（届时 MBTiles→gpkg 转换成本也低）。

## 5. 实施清单（选 B 后）

1. 后端：`POST /offline-basemaps`（区域+zoom+bbox → 打包任务）+ 打包 worker（GWC seed → zip → latest.json 同款清单）+ `GET /offline-basemaps`（列表）；
2. PC 端：LayerManagementView 离线包管理页（创建/进度/删除）；
3. App 端：`mobile/offline/packages.js`（下载/校验/解压/删除，仿 updater.js）+ MobileMapView 本地瓦片源接入 + 「我的」入口；
4. 验收：离线包制作端到端（泗洪演练区域）、App 断网后底图+地块层可用、在线回落无闪烁、sha256 校验失败回滚。
