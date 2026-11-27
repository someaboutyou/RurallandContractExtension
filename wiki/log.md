# Wiki 操作日志（append-only，勿改写历史）

## [2026-11-24] ingest | AI 助手可识别性收口：操作地图 + 中文 docstring 全覆盖 + lint 防复发
变更要点：起因=用户问"地块互换在哪个页面"AI 助手答"没有该功能"——互换是调查结果对话框内按钮级功能，接口为英文命名 POST，wiki 三处（页面地图/接口目录/源码）均无中文语义。修复：① survey-contractors.md 补"调查结果对话框=全部结构变更操作唯一入口"操作地图（互换/划转/分户/合户/注销/切割/移除/撤回的按钮位置、前置条件、落库方式）；② 新增 scripts/endpoint_docstrings.py（AST 解析端点 docstring），165 个缺中文 docstring 的端点全部补齐（270/270），catalog 摘要改取 docstring 首行（wiki-generate._catalog_summary），openapi 缓存离线回填 164 处 description，api_meta 98/117 条目中文摘要（swap-candidates 现可按"互换"命中）；③ 新增 wiki/pages/dialogs.md（44 个对话框宿主/用途索引，含 7 个死组件清单）；④ lint 新增两条防复发规则：端点缺中文 docstring 告警、被引用对话框未记载告警。闭环验证：endpoint_docstrings 扫描 0 缺口、py_compile 全过、wiki-generate --check 产物新鲜、search_api 目录含中文互换摘要。

## [2026-11-21] ingest | 兜底工具完全体：call_api 准入策略单源化
变更要点：新增 wiki/pages/api/api-policy.md（front-matter: mode/deny/tags 中文别名）——call_api 兜底工具能调哪些接口由 wiki 声明而非代码；raw/backend-openapi.json 缓存（wiki-generate --fetch-api 从后端 /openapi.json 刷新）→ 生成 orchestrator/app/api_meta.py（117 个放行 GET 接口，非 GET 与 */download 内置排除）；tools.py 新增 search_api/call_api 两工具（catalog.md 补 tool 块）；main.py 系统提示加数据兜底段；lint 新增 api-policy 对账 + api_meta 新鲜度。闭环验证：search_api 中文/英文关键词命中；call_api 真链路返回李继红数据；非法路径/策略外路径结构化拒绝；LLM 工具环自主走 search_api→call_api 答对发包方统计；回归查询无退化。

## [2026-11-19] ingest | 生成化第二波：工具 docstring + 规则口径改为 wiki 单一事实源
变更要点：catalog.md 新增 8 个 ```tool 文档块（完整 docstring 含 Args 段，AgentScope schema 的生成源）→ 生成 orchestrator/app/tool_meta.py，tools.py 的 _wrap 运行时注入 docstring（手写 docstring 收敛为一行摘要兜底）；data-quality.md 规则表加 id 列（9 条规则）→ 生成 orchestrator/app/rules_meta.py，rules.py 的 issue severity 与 rule 标识改从 META 取（issue 新增 rule 字段）；lint 新增 tool 块覆盖对账（缺块=错误）、规则 id 双向对账、两个新产物新鲜度检查。闭环验证：META 真实流入 FunctionTool schema（参数描述/GUI 步骤词汇表均来自 wiki 文案）；规则引擎 issue 的 rule/severity 与 wiki 表一致；塞坏产物 → lint FAIL → regenerate → PASS。

## [2026-11-19] ingest | 生成化：PAGE_HINTS 改为从 wiki 编译
变更要点：7 张 page-map 补 hint front-matter（运行时注入文案，data-imports 从正文实测控件提炼）；新增 scripts/wiki-generate.py（产物 frontend/src/copilot/pageHints.generated.js，--check 验新鲜度）；pageInstructions.js 改为 import 生成文件（不再手写数组）；lint 新增 hint 必填 + 产物过期检查；wiki_lib.py 抽公共解析。闭环验证：塞坏产物 → lint FAIL → 重新生成 → PASS；前端构建通过。

## [2026-11-19] ingest | wiki 骨架初始化（Karpathy LLM Wiki 模式落地）
变更要点：建 SCHEMA.md / index.md / log.md / raw 快照（前后端路由）；按 PAGE_HINTS 与源码实际控件录得 7 张页面地图；录得上传 SOP（控件文案来自 DataImportView.vue 实测）；录得 API 目录（tools.py 8 工具 ↔ 主后端端点）；录得数据体检规则（rules.py 口径）。新增 scripts/wiki-lint.py 自动对账。手写代码（PAGE_HINTS/tools.py/rules.py）暂为运行时实现，wiki 为对账基准。
