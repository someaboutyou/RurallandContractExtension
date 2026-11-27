---
kind: api
---

# API 目录：编排层工具 ↔ 主后端端点

> 工具实现：`orchestrator/app/tools.py`（build_tools）。所有调用带**用户短时 token**打回
> 主后端，权限由主后端既有体系统一校验（require_permission / ensure_code_in_scope）——
> 编排层不做权限判断。响应统一 `{"data": …}` 信封，工具侧已剥壳。

## 农户 / 家庭成员

- GET /contractors — 按户主/成员/身份证/地址检索承包方（参数 keyword/name/member_name/id_no/address/page）；权限 `contractors.view`；工具 `search_households`
- GET /contractors/{code} — 户详情（基本信息 + familyMembers + contracts）；工具 `get_household_detail`
- GET /copilot/household-parcels — 按户直查承包地块明细（query 参数 `code`=承包方编码）；权限 `contractors.view` + 数据范围闸门；工具 `get_household_parcels`
- GET /dictionaries/options/{dict_type} — 字典码表（码→名）；工具 `get_dictionary_options`；常用 type：`nyt2539_c20_relation_to_head`（与户主关系，NY/T 2539 C.20）

## 数据体检（编排层本地判定，不落库）

- 工具 `check_household_data_quality`：调 GET /contractors/{code} + 关系字典，判定内核在
  `orchestrator/app/rules.py`（口径见 [rules/data-quality.md](../rules/data-quality.md)）

## 调查批次

- GET /surveys/batches — 批次列表（分页）；工具 `get_survey_batches`
- GET /surveys/batches/{batch_id}/stats — 批次统计（发包方/承包方/成员/地块/合同数量与进度）；工具 `get_batch_stats`

## 编排层内部（无后端端点）

- `request_gui_task` — GUI 任务单桥（参数 route/goal/instruction/steps）：登记任务单带回前端执行器。
  只在"无现成接口、必须操作页面 UI"时用；步骤词汇表见 [sop/upload-data.md](../sop/upload-data.md)。

## 会话链路（供排查，模型不可直接调用）

- POST /copilot/chat — 前端 → 主后端（鉴权/读 LLM 配置/签发短时 token）→ 编排服务 8010
- POST /llm/chat/completions — PageAgent 浏览器内直连通道（全项目唯一不包 data 信封的接口）

## 工具 docstring（生成源，唯一事实源）

> 下面每个 ```tool 块 = 一个工具的完整 docstring（含 Args 段）。
> `wiki-generate.py` 把它们编译成 `orchestrator/app/tool_meta.generated.py`，
> `tools.py` 的 `_wrap` 在运行时用 META 注入 docstring → AgentScope 据此生成 LLM function schema。
> **改工具说明只改这里**，然后 ingest → generate → lint 三步走完。

```tool search_households
按条件检索承包农户（户主）。

Args:
    keyword: 综合关键词（姓名/编码/身份证/电话/地址任一匹配）
    name: 按户主姓名模糊搜索
    member_name: 按家庭成员姓名搜索（查"某人属于哪一户"时用）
    id_no: 按身份证号（支持片段）搜索
    address: 按地址搜索
    page: 页码，每页 10 条
```

```tool get_household_detail
查一户的完整信息：基本信息、家庭成员清单、承包合同。

Args:
    contractor_code: 承包方编码（search_households 结果里的 code）
```

```tool get_household_parcels
查一户的承包地块明细（地块编码/名称/合同面积等）。

Args:
    contractor_code: 承包方编码
```

```tool check_household_data_quality
对一户做"填写有没有问题"的体检：身份证校验位、与户主关系缺失/无效、
户主唯一性、性别与身份证不一致、重名、身份证重复等。判定口径见 rules/data-quality.md。

Args:
    contractor_code: 承包方编码
```

```tool get_survey_batches
列出调查批次（名称、状态、时间）。
```

```tool get_batch_stats
查一个调查批次的统计：发包方/承包方/家庭成员/地块/合同数量及进度。

Args:
    batch_id: 批次 ID（get_survey_batches 结果里的 id）
```

```tool get_dictionary_options
查字典码表（码 → 名称），用于解读业务数据里的代码字段
（如 nyt2539_c20_relation_to_head=与户主关系）。

Args:
    dict_type: 字典类型编码
```

```tool search_api
按关键词搜索可用的只读 GET 接口目录，返回候选接口的路径、摘要与参数。
固定查询工具覆盖不到的数据需求，先用它发现接口，再用 call_api 调用——
不要凭空猜测路径直接 call_api。

Args:
    keyword: 资源英文词（contractors / households / surveys / contracts /
    issuers / dictionaries 等）或接口中文摘要里的词
```

```tool call_api
调用准入目录内的只读 GET 接口（兜底查询）。path 必须来自 search_api 的结果；
路径中的 {占位符} 用 params 里的同名键填充，其余键作为 query 参数。
只放行 wiki/pages/api/api-policy.md 准入策略内的接口：策略外路径、写接口、
下载类一律拒绝且不要重试。响应过大时会被裁剪——换更精确的过滤参数，
而不是反复拉全量。

Args:
    path: 接口路径（可含 /api/v1 前缀，会自动剥掉），如 /contractors
    params: 参数字典；路径参数（如 template_key）与 query 参数混在一起传
```

```tool request_gui_task
当任务必须操作页面 UI 才能完成（无现成接口、或需要跨页面表单操作）时，
申请一个 GUI 任务单交给前端页面执行器。

Args:
    route: 目标页面路由，如 /data-imports
    goal: 一句话任务目标，如"创建上传批次并上传文件"
    instruction: 给页面的完整中文操作指令（执行器失败时作为 LLM 兜底的提示）
    steps: 结构化步骤列表（推荐，前端零模型调用执行）。每步一个对象：
        {"action": "click", "target": "新建批次"}           按可见文字/CSS 点击
        {"action": "fill", "target": "批次名称", "value": "xx"}  填输入框（target=placeholder/label）
        {"action": "select", "target": "区域", "value": "泗洪县"} 下拉选择（含 el-select）
        {"action": "upload", "target": "上传文件", "file_names": ["a.zip"]} 注入会话附件
        {"action": "ask_user", "question": "批次名用默认值『xx』吗？"}  弹确认卡等用户回答
        {"action": "wait", "ms": 1000}                      等待
        {"action": "verify", "target": "提交", "expect_contains": "成功"} 校验页面状态
```

## 加新工具的约定

1. `tools.py` 加实现函数（docstring 可只留一行摘要，完整说明写在上面 ```tool 块）+ build_tools 注册；
2. 本页补一行 `METHOD /path` + 对应 ```tool 块（lint 会对账端点与块覆盖）；
3. `index.md` 不用改（本页是单文件目录页）；跑 ingest → generate → lint。
