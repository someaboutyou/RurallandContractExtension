---
kind: api-policy
mode: all-get
deny: /copilot, /llm, /app-updates
source: wiki/raw/backend-openapi.json
tags: Surveys=调查, Contractors=承包方, Issuers=发包方, DataCenter=数据中心, DataImports=数据导入, DataExports=数据导出, Requests=申请, ContractTemplates=合同模板, Regions=区域, MapLayers=地图图层, GIS=地理, Dictionaries=字典码表, Dashboard=工作台, WorkflowDefinitions=流程, SurveyTemplates=调查模板, Users=用户, Roles=角色, Permissions=权限, Tenants=租户, License=授权, Auth=认证, System=系统
---

# call_api 接口准入策略

`call_api` 兜底工具能调用哪些接口，由本页 front-matter 声明——**改准入不改代码，改完跑
`python scripts/wiki-generate.py` 重新生成 `orchestrator/app/api_meta.py`，lint 对账**。

## 机制

- `mode: all-get` — 后端所有 GET 查询接口默认放行（129 个，白名单没法维护）。
- `deny` — 路径前缀黑名单（逗号分隔）。匹配发生在**剥掉 `/api/v1` 前缀之后**的路径上。
- 生成器内置两条硬规则（front-matter 关不掉）：
  1. 非 GET 方法永不放行——写操作必须走 GUI 任务单（人工确认）；
  2. 路径以 `/download` 结尾的接口永不放行——二进制响应会撑爆模型上下文。

## deny 条目与理由

| 前缀 | 理由 |
|---|---|
| `/copilot` | 防递归：模型经 call_api 调回聊天链路套娃自己 |
| `/llm` | 同上，LLM 代理接口不给模型开放 |
| `/app-updates` | 客户端升级通道，与业务查询无关，且含安装包下载 |

## 何时收紧

发现某 GET 接口"重但无用"（如全量打印数据）、或被模型滥用时，把前缀加进 `deny`
重新生成即可。`search_api` 只会展示策略放行的接口，deny 是对模型不可见的。

## 数据契约

- 接口清单唯一来源：`wiki/raw/backend-openapi.json`（发布构建时由
  `wiki-generate.py --fetch-api` 从后端 `/openapi.json` 抓取刷新）。
- lint 对账：deny 前缀必须至少匹配到一个真实后端路径（防手滑写错前缀）；
  `api_meta.py` 纳入产物新鲜度检查（wiki/缓存有变更未生成 = FAIL）。
