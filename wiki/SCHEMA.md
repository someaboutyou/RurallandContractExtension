# LLM Wiki — Schema（本 wiki 的组织约定与工作流）

> 模式来源：Karpathy LLM Wiki（gist.github.com/karpathy/442a6bf555914893e9891c11519de94f）。
> 本项目的**改造式采纳**：生产侧（三层 + ingest/lint 循环）照搬；消费侧不用"自由问答"，
> 而是**程序化注入**——wiki 页面是前端 `PAGE_HINTS`、编排层 `page_hints`、工具集与校验口径的生成源头。

## 三层结构

| 层 | 位置 | 谁写 | 规则 |
|---|---|---|---|
| raw | `raw/` | 人（或脚本生成快照），**只读不可变** | 唯一事实来源；每份文件头部注明生成日期与再生成命令；wiki 与 raw 冲突时以 raw 为准 |
| wiki | `pages/` + `index.md` + `log.md` | **LLM 全权写**，人只读不写 | 本 schema 约束其结构 |
| schema | 本文件 | 人和 LLM 共同演进 | 改约定先改这里 |

## 页面规范

### front-matter（必填）

```markdown
---
kind: page-map      # page-map | api | sop | rules | dialogs-index
route: /data-imports        # page-map 必填：与前端路由一致（lint 对账）；dialogs-index 无 route
component: DataImportView   # page-map 必填：views/ 下的组件名（lint 对账）
hint: 数据导入页：…          # page-map 必填：运行时注入文案（生成器提取，single line）
source: orchestrator/app/rules.py   # rules 必填：口径的代码出处（lint 对账）
---
```

### 生成化（消灭手写双写）

运行时实现不再手写，从 wiki 编译：

| 产物 | 源 | 消费方 |
|---|---|---|
| `frontend/src/copilot/pageHints.generated.js` | pages-map 的 `route` + `hint` | `pageInstructions.js`（PageAgent 页内提示）+ 请求里的 `page_hints`（编排层规划） |

命令：`python scripts/wiki-generate.py`（`--check` 只验新鲜度）。**产物禁止手改**；
lint 会把"wiki 变了但产物没重新生成"判为 ERROR。

标准闭环：**ingest（改 wiki）→ generate → lint**，三步全过才算完成。

### 目录与命名

| 目录 | 放什么 | 命名 |
|---|---|---|
| `pages/pages-map/` | 页面地图：路由 ↔ 功能 ↔ 关键控件（选择器/可见文字/placeholder） | 路由 slug，如 `data-imports.md` |
| `pages/dialogs.md` | 对话框索引：全部 *Dialog.vue 的宿主与用途；新增对话框必须登记（lint 检查） | 固定 `dialogs.md` |
| `pages/sop/` | 操作剧本：分步流程 + **默认值生成规则** + 确认点 | 场景名，如 `upload-data.md` |
| `pages/api/` | API 目录：工具 ↔ 后端端点 ↔ 权限要求 ↔ 适用场景 | 业务域，如 `catalog.md` |
| `pages/rules/` | 业务规则：字段口径、校验规则、错误分级 | 规则域，如 `data-quality.md` |

### 写作粒度（硬要求）

- **机器可执行**：控件必须写"怎么找到它"——可见文字、placeholder、CSS 类名，不写"在页面上方那个按钮"。
- SOP 里的**默认值规则写成可解析的规则**（如 `导入名称 = {区域名}{yyyy年MM月}数据导入`），不要全靠模型发挥。
- 每页 ≤ 150 行；超过就拆页。交叉引用用相对链接。
- 每个断言要能追溯到 `raw/` 或代码；查不到的不要写。

## 三个操作

### ingest（材料进来那一刻就编译）

触发：路由/页面改动、后端加接口、校验口径调整、新增业务模块。
流程（交给 LLM agent）：

1. 读 `git diff` / 相关代码；
2. 更新受影响的 `pages/` 页面（一篇源常牵动 3~5 页：页面地图 + API 目录 + 相关 SOP + index）；
3. 同步更新 page-map 的 `hint` front-matter（运行时文案要跟着正文变）；
4. 与 raw/ 或代码冲突的旧说法就地改写，拿不准的标 `<!-- 待核实 -->`；
5. 更新 `index.md`、追加 `log.md`；
6. **跑 `python scripts/wiki-generate.py` 刷新运行时产物，再跑 lint**。

### query（先读 index 再下钻）

回答业务问题前先读 `index.md` 定位相关页；好答案值得归档回 wiki（新页或并入既有页）。

### lint（体检，已自动化）

```bash
python scripts/wiki-lint.py
```

检查项：index 与 pages 互链一致；page-map 的 route/component 与前端路由对账；`PAGE_HINTS` 与 page-map 漂移告警；api 目录的 `METHOD /path` 与后端真实端点对账；**tools.py 注册的每个工具都要有 ```tool 文档块（缺块 = 错误）**；**wiki 规则表的每个 id 必须被 rules.py 使用**；三个生成产物新鲜度（过期 = 错误）；rules 页 source 文件存在；log.md 新鲜度；**端点缺中文 docstring 告警（AI 接口目录检索不到业务词）**；**被引用的对话框组件未在 wiki 记载告警（"在哪个页面"类问题答不上）**。**ingest 之后必跑 lint；exit code 非 0 不能交付。**

## 消费映射（wiki → 运行时）

| wiki 页 | 消费方 | 注入点 |
|---|---|---|
| `pages-map/*` | PageAgent + 编排层 | 前端 `pageHints.generated.js`（生成）→ `pageInstructions.js` 的 `PAGE_HINTS` / 请求里的 `page_hints` |
| `pages/sop/*` | 编排层（规划 GUI 任务单 steps） | 系统提示 + `request_gui_task` 的 steps 词汇表 |
| `pages/api/catalog.md` 的 ```tool 块 | AgentScope LLM function schema | `orchestrator/app/tool_meta.py`（生成）→ `tools.py` 的 `_wrap` 运行时注入 docstring |
| `pages/rules/*.md` 规则表 | 编排层判定内核 | `orchestrator/app/rules_meta.py`（生成）→ `rules.py` 的 issue severity 与 rule id |

运行时现状（2026-11-19 起全部生成化）：wiki 是 `PAGE_HINTS`、工具 docstring、规则
severity/口径的**唯一事实源**；`tools.py` / `rules.py` 只保留检测与业务逻辑实现，
说明性内容一律改 wiki → ingest → generate → lint。

## log.md 格式

```markdown
## [yyyy-mm-dd] ingest|query|lint | 一句话标题
变更要点：…
```

统一 `## [日期] 操作 | 标题` 前缀，`grep "^## \[" log.md` 即可回溯。
