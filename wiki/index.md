# Wiki 总索引（query/注入前先读本文件）

> 每页一行摘要；ingest 后由 LLM 更新本文件。lint 检查本索引与 pages/ 互链一致。

## 页面地图（pages-map）

- [pages/pages-map/data-imports.md](pages/pages-map/data-imports.md) — 数据导入页：批次表格、新建批次对话框（导入名称/数据提供单位/区域代码）、上传对话框（GDB/国标包）全部控件口径
- [pages/pages-map/data-exports.md](pages/pages-map/data-exports.md) — 数据导出页：选内容与范围提交导出任务，完成后列表下载
- [pages/pages-map/surveys.md](pages/pages-map/surveys.md) — 调查批次管理页：批次列表、新建入口、详情内分配/确认/跳过
- [pages/pages-map/survey-contractors.md](pages/pages-map/survey-contractors.md) — 承包方管理页：户列表、调查结果对话框（地块互换/划转/分户/合户/注销等全部结构变更操作的操作地图）
- [pages/pages-map/issuers.md](pages/pages-map/issuers.md) — 发包方管理页：按区域筛选，新增/编辑村集体经济组织
- [pages/pages-map/gis.md](pages/pages-map/gis.md) — 一张图 GIS 页：左侧图层面板勾选图层；地图区域不建议点击操作
- [pages/pages-map/users.md](pages/pages-map/users.md) — 人员权限页：用户与角色管理，敏感操作须先确认

## 操作 SOP（sop）

- [pages/sop/upload-data.md](pages/sop/upload-data.md) — "帮我上传数据"剧本：建导入批次→确认默认名→上传附件→验证，含默认值规则与区域占用确认点
- [pages/sop/query-routing.md](pages/sop/query-routing.md) — 查询路由与批次口径：户级 API 全局可查、批次/页面是组织口径，查询禁开页面、写操作才申请 GUI 任务单

## API 目录（api）

- [pages/api/catalog.md](pages/api/catalog.md) — 编排层工具 ↔ 主后端端点对照，含权限要求与适用场景
- [pages/api/api-policy.md](pages/api/api-policy.md) — call_api 兜底工具的接口准入策略（all-get + deny 黑名单 + 内置硬规则），改准入只改这里

## 业务规则（rules）

- [pages/rules/data-quality.md](pages/rules/data-quality.md) — 承包方/成员数据体检口径：身份证 GB11643、性别一致性、户主唯一、关系码字典、重名重号及 error/warning 分级

## 对话框索引

- [pages/dialogs.md](pages/dialogs.md) — 全部 *Dialog.vue 组件的宿主与用途索引；新增对话框必须在此登记（lint 检查"被引用但未记载"）
