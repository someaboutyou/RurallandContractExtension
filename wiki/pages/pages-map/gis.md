---
kind: page-map
route: /gis
component: GisView
hint: 一张图 GIS 页：左侧图层面板可勾选显示/隐藏图层；地图区域内不建议做点击操作（容易点到地图本身或触发测量）。
---

# 一张图 GIS 页

## 页面功能
地图展示；左侧图层控制面板可勾选显示/隐藏图层。

## 关键控件
- 图层面板：左侧面板内 checkbox

## 坑
- 地图区域内**不建议做点击操作**（容易点到地图本身/触发测量）。
- WMTS style 必须全限定名；图层空白问题走 geoserver-layer-troubleshoot，不是 agent 的活。
