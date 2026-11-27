# 移动端权属增录设计方案（参考农地通 obligee 页组）

> 状态：**待评审**。评审通过后按本文分阶段实施。
> 参照物：农地通 APK（uni-app）权属管理模块——fbf/cbf/jtcy/cbdkxx 列表+详情+新增 13 个页面。
> 硬约束：本项目有权限体系、状态机、必填闸门三大闸，**农地通"移动端本地直写 SQLite"的架构不可照搬**。

## 1. 农地通的做法 vs 我们的约束

| 维度 | 农地通 | 我们 |
|---|---|---|
| 数据写入 | 端内 SQLite 本地库 + 后台同步（up_db 上传数据包） | 只写后端 REST，服务端裁决一切 |
| 写权限 | 无（谁能登录谁全能写） | `is_task_write_privileged` + 任务行 `canWrite`（前端只消费，默认 False） |
| 状态机 | 无 | `resolve_saved_survey_status` 服务端自算，前端回传状态仅当"用户显式选择" |
| 必填闸门 | 无 | 前端预检与后端 schema 同源，红星口径一致，文案逐条点名 |
| 定案动作 | 无状态概念 | confirmable/terminal/locked 三集合 + `!hasPendingOperations` |

**结论**：移动端增录必须是"把后端已有写路径搬到手机上"，而不是新建旁路。

## 2. 场景拆分（关键设计决策）

农地通的 obligee CRUD 实际覆盖两个不同场景，我们的解法不同：

### 场景 A：任务内补录（已基本覆盖，做增强）

调查员领到任务（分配到自己名下）→ 录入/修改该户的承包方、家庭成员、地块信息。
现状：`MobileTaskDetailView` 已实现，`canWrite` 已按后端判据消费，`MemberEditPopup` 已有成员编辑。

**增强项（P1，随本方案一起做）**：
1. 成员编辑弹层字段与后端 schema 对齐复查（cyzjlx/cyxb/yhzgx/sfgyr 走字典，不硬编码）；
2. 地块结果行（cbdkxx）的字段编辑：htmj/yhtmjm/dklb/tdlylx/dldj/tdyt/sfjbnt 等，
   复用 PC 端 `ParcelInfoPanel` 的字段口径，移动端只做表单化；
3. 必填闸门前端预检：与后端 schema 同源（抽取共享校验规则到 `utils/validators.js`，禁止两份手写）。

### 场景 B：无任务的现场新建（新户/新地块，农地通的核心卖点）

外业遇到库里没有的户（漏分派、新增户），现场直接建户录入。
**必须走后端既有路径**：`POST /surveys/batches/{batch_id}/issuers`（批次内新增发包方/户行）
→ `POST .../tasks`（如需显式建任务）→ 结果写路径与场景 A 完全一致。

**新增后端接口（仅 1 个）**：
`POST /surveys/batches/{batch_id}/issuers` 已存在（survey.py:368），先核实其是否：
- 校验操作者 `is_batch_privileged`（分配/改派豁免）或任务写权限；
- 落批次/租户/区域约束。
若已齐备则**后端零改动**；缺口在 `backend-permission-verify` 增补验收用例。

## 3. 移动端页面规划

| 页面 | 路由 | 内容 | 权限 |
|---|---|---|---|
| 权属列表 | `/m/obligee` | 按区域/关键字搜户（复用 `GET /gis/search`），展示户清单+调查状态 | `contractors.view` |
| 新建户向导 | `/m/obligee/new` | 步骤条：选批次 → 发包方(自动带出) → 承包方必填项 → 成员(可选后补) → 提交 | 同上 + 后端再拦 |
| 户详情 | `/m/obligee/:uid` | 跳转 MobileTaskDetailView 复用（同一路由参数协议 batchId+contractorUid） | — |

交互原则：
- 新建户**先建承包方行再进详情补地块**，不在一个巨型表单里一次录完（外业节奏决定的）；
- 提交失败时错误文案逐条展示（闸门文案 `"；".join(errors)` 原样呈现）；
- 列表页进 keep-alive，详情/向导不进。

## 4. 验收清单（评审通过后建用例）

1. `backend-permission-verify`：新增 issuers 接口的写权限用例（无权 403、跨批次 403）；
2. `required-field-gate`：移动端预检规则与后端 schema 断言同源（规则抽取后的单测）；
3. 手工验收：无权限账号进 `/m/obligee` 能看不能写；canWrite=False 时按钮隐藏且接口 403 双向一致；
4. 状态断言：新建户不携带前端状态，落库状态由服务端 `resolve_saved_survey_status` 决定。

## 5. 明确不做

- 不做端内离线库/本地 SQLite 直写（依赖离线底图方案落地后再评估"离线录入+回传"）；
- 不做地块勾绘移动端化（按既定边界留在 PC 端，正式界址点用 RTK）；
- 不做 fbf（发包方）独立新增页——发包方随批次/村管理，移动端只读展示。
