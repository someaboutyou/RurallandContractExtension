# 农户扫码门户（免登录查本户 + 字段级纠错）设计

> 2026-11-28 与姜志伟逐项确认后的定稿。核心诉求：农户**不登录**，扫一个统一二维码，
> 拍身份证 OCR 定位本户，查看脱敏后的本户情况，并可对字段提出纠错建议；
> 调查员直接修改，全程留痕可追溯。

## 一、已确认的关键决策（勿反复）

| # | 决策 | 内容 |
|---|---|---|
| D1 | **全系统一张码** | `https://<host>/p` 静态链接。二维码不是凭证，只是入口。代码预留 `?v=<村组码>` 参数，将来可平滑升级为一村一码 |
| D2 | **强制重拍，不许手填** | OCR 失败只能重拍，不提供证件号手动输入框——把门槛从"知道号码"抬到"拿到证件影像" |
| D3 | **先只上监控** | 不做人证合一/短信绑定。靠限频 + 脱敏 + 审计兜底 |
| D4 | **纠错≠审核流** | 不走 request_cases / 工作流。农户只写"建议值"，**调查员直接改**，改与不改都留痕 |
| D5 | **字段输入口交互** | 农户端与调查端都在字段输入框上操作，不做 diff 表格 |
| D6 | **采纳后提示重出** | 已生成的合同/申请书变为过期件，弹提示 + 留"待重出"状态 |

**业务合理性**：二轮延包调查信息本就要村组公示（户主、成员、地块、面积），本村人见本村数据不是新增泄漏。要守住的是：不跨区域、不批量、不留存个人信息。

## 二、鉴权模型（易错点最多，先读）

四个接口两种级别：

| 接口 | 鉴权 |
|---|---|
| `POST /api/v1/public/farmer/lookup`（multipart 图片） | 完全匿名 + 限频 |
| `GET /api/v1/public/farmer/profile` | 农户会话令牌 |
| `POST /api/v1/public/farmer/corrections` | 农户会话令牌 |
| `GET /api/v1/public/farmer/my-corrections` | 农户会话令牌 |

令牌要点：

1. **独立密钥** `HMAC-SHA256(jwt_secret_key, "farmer-portal:v1")` —— 与登录态 JWT 分域，互不能伪造。
2. **载荷**：`{typ:"farmer_view", aud:"farmer-portal", sub:<contractor_uid>, via, iat, exp}`，30 分钟。不带角色/权限概念。
3. **独立请求头 `X-Farmer-Token`**，不碰 `Authorization`（避免与 `oauth2_scheme`/`TokenDep` 共用解析路径）。
4. **校验四步**：验签 → `aud=="farmer-portal"` → `typ=="farmer_view"` → 未过期。任一失败统一 401。
5. **反向断言**：`get_current_user` 增加 `payload.get("type") != "access" → 401`，把"农户令牌进不了登录态"从碰巧安全变成显式安全。
6. 前端令牌放 `sessionStorage`（关页即失效）。

匿名 lookup 的"鉴权"= 限频 + 输入收敛 + 统一文案 + license 闸：

| 防线 | 参数 |
|---|---|
| 单 IP | 10 分钟 5 次 / 24 小时 20 次 |
| 单证号(hash) | 24 小时 10 次 |
| 连续失败 | 5 次 → 锁 10 分钟（login_throttle 口径） |
| OCR 并发 | 全局 2（BoundedSemaphore），超出提示稍后再试 |
| 输入 | ≤5MB、jpg/png、魔数校验、解码后 ≤4096px |
| 统一文案 | 查无 / 限频 / OCR 失败 同一句话，防枚举 |
| license | ⛔ 白名单**不放行** `/api/v1/public`——授权失效则门户整体不可用 |

数据层最后防线：

- `profile` / `corrections` **不接受任何查询参数定位户**，只认令牌 `sub`。
- 匿名会话无 `data_scope`，但 ORM 全局过滤器（`db/session.py`）按 license 区域过滤对匿名 SELECT 同样生效 → 跨县 404。
- 白名单 DTO，不复用 `_serialize_detail`（含内部字段）。
- 户定位必须用 `contractor_uid`（`get_contractor` 按 cbfbm 取 `id desc`，跨批次不唯一）。

## 三、链路

```
扫码 /p → 拍摄引导页（首次展示，localStorage 记忆"不再提示"）
  → 勾选隐私告知 → 拍身份证(<input capture>) → 压缩上传
  → 服务端质量预检（太小/太暗/模糊 → 具体指导文案，仍计限频失败）
  → 服务端 OCR 提取证号（校验位）
  → 找户：户主 cbfzjhm 优先，未中查家庭成员 cyzjhm（成员视角同样可进详情）
  → 竖拍兜底：原图失败自动 90/180/270° 旋转重试（引擎方向分类器通常已直接处理）
  → 查无 → 友好提示「已识别到「张*」的证件，但未查询到该户信息」；限频/OCR失败 → 统一文案
  → 签 30 分钟令牌 + 确认摘要（村组 / 户主姓氏 / 家庭人数）
  → 用户点"是我的" → GET profile（白名单 DTO）
  → 字段右侧「有误」→ 填建议值 + 理由 + 证据照片 → 提交
  → 调查端：户行角标 / 弹窗批注（建议值+理由+[采用][不改了]）
  → 调查员保存（走既有 update_contractor）→ 保存后调 resolve 判定
  → 农户再扫可看回音（最近 5 条）
```

### 拍摄体验口径（2026-11-28 定）

- **不复刻 App 端"实时取景框+自动拍摄"**：那需要 `getUserMedia`（HTTPS 强制）
  和逐帧边缘检测；`<input capture>` 调系统相机画质更好且 http 可用。
  实时取景框留作 HTTPS 部署确定后的升级项（拍照入口已独立成函数，可平滑换）。
- **已做轻引导**：拍摄前 SVG 示意引导页（横放/头像朝左/避反光/四角完整）；
  拍完后服务端质量预检给出可指导的具体文案（`ocr_service.assess_quality`）：
  - `too_small`：证件最短边 <400px → "拿近一点"
  - `too_dark`：全图平均亮度 <60 → "光线太暗"
  - `too_blur`：640 工作分辨率下边缘 std <15（标定：清晰~21.7 / 模糊~12.3）
- 质量失败**计限频失败次数**（防垃圾图绕过连败锁定），审计落 `quality:*` reason。
  误拦率观察点：`farmer_portal_logs` 里 `quality:too_blur` 占比过高就调低阈值。

## 四、数据表

### `farmer_corrections`（新增，核心）

```
id / tenant_code / region_code / created_at / updated_at
contractor_uid   String(36) index          ← 稳定身份，不用 cbfbm
cbfbm            String(18)                ← 冗余展示用
cbfmc            String(50)
target_table     String(32)                survey_cbf_result | survey_cbf_jtcy_result | survey_dk_result
target_uid       String(36)                contractor_uid / member_uid / parcel_uid
field_key        String(64)                库字段名，白名单校验
field_label      String(120)               中文快照
old_value        Text                      提交时服务端读库
new_value        Text                      农户建议值
reason           Text                      农户理由（为什么觉得有错）
evidence_files   JSON                      证据照片相对路径数组（≤5 张）
status           String(16) index          pending / accepted / rejected
applied_by       Integer                   调查员 user id
applied_by_name  String(50)
applied_at       DateTime(timezone=True)
applied_value    Text                      实际写入值（可 ≠ new_value，"改写采纳"）
change_record_id Integer                   → survey_change_records.id（接入后回填）
review_note      Text                      不改时的说明（必填于 rejected）
submitted_ip     String(64)
submitted_ua     String(255)
```

### `farmer_portal_logs`（新增，监控载体）

```
id / tenant_code / region_code / created_at
event            String(32)   lookup_ok / lookup_fail / profile / correction_submit
ip               String(64)
id_no_hash       String(64)   sha256(salt+证号) 前 32 位，不存明文
contractor_uid   String(36) nullable
result           String(16)   ok / fail
reason           String(120)  ocr_failed / not_found / throttled / ok
ua               String(255)
```

巡检指标（每日脚本）：单 IP 日查不同证号 ≥5、单证号日查 ≥10、单 IP 失败率 ≥30% 且 ≥10 次、全局 OCR 失败率 ≥25%。

### `survey_change_records` 加 1 列

`farmer_correction_id Integer NULL` —— 把"为什么改"接进正式变更档案。v1 由 resolve 端点回填当前可得的关联，调查模块深关联后续接入。

## 五、展示白名单（profile 下发字段）

| 字段 | 形态 |
|---|---|
| 户主姓名 / 户编码 / 村组 / 地址 | 明文（公示级） |
| 本人证件号 | **不下发**（前端用自己输入的号展示"本人"） |
| 其他成员证件号 | 后 4 位 |
| 成员手机号 | 不下发 |
| 地块 | 编码 / 名称 / 合同面积 / 实测面积 / 是否基本农田 / 四至 |
| 合同 | 编号 / 起止 / 总面积（亩）/ 签订日期 |
| 调查状态 | survey_status 文案 |
| 权证 | v1 不给（`cbjyqz` 无 cbfbm 直连，关联链待确认后补） |

⛔ 不下发：审核意见、调查员、变更历史、原值、内部主键 id、`generated_request_no`。

## 六、纠错判定规则（resolve，登录态）

保存后前端调 `POST /api/v1/farmer-corrections/resolve`（body: correction_ids）：

| 保存后字段值 | 判定 |
|---|---|
| == 建议值 | accepted，applied_value=实际值 |
| == 原值（没动） | 保持 pending（不误伤未处理项） |
| 两者皆非 | accepted（改写采纳），applied_value=实际值 |
| 显式点[不改了] | rejected，review_note 必填 |

⽩名单字段集：承包方 `cbfmc/cbfzjhm/lxdh/cbfdz/yzbm/group_region_code`、成员 `cyxm/cyzjhm/yhzgx/cybzsm/sfgyr`、地块 `dkmc/scmj/dkdz/dknz/dkbz`。
⛔ 白名单外 field_key（含 `tenant_code`、`contractor_uid` 等系统字段）整单拒绝。

## 七、越权验收矩阵（`scripts/_verify_farmer_portal_scope.py`）

| # | 攻击 | 期望 |
|---|---|---|
| 1 | 农户令牌调 `/api/v1/users` | 401 |
| 2 | 农户令牌调 `/api/v1/contractors` | 401 |
| 3 | 无令牌调 profile | 401 |
| 4 | 篡改令牌任意一位 | 401 |
| 5 | 过期令牌 | 401 |
| 6 | profile 传 `?cbfbm=` 他人 | 仍只返回令牌那户 |
| 7 | 纠错提交白名单外字段 | 400 |
| 8 | 纠错 target_uid 与令牌户不符 | 400 |
| 9 | 同户同字段重复 pending | 409 |
| 10 | 限频：连续 6 次 lookup | 第 6 次统一文案拒绝 |
| 11 | 合成身份证图 lookup 成功链路 | 返回 token+摘要，本人视角字段正确 |

## 八、合规

身份证照片含人脸与证件号，属敏感个人信息：页面上传前必须勾选"仅用于查询本人承包信息，处理后立即丢弃，不保存"；图片只在内存处理，不落盘、不入日志、不返回原图。

## D7 地块位置纠错 + 真实底图（2026-11-29）

- 地块地图页改用天地图影像底图（img_w + cia_w 注记，与主应用同一 tk），视图 EPSG:3857，登记边界红线叠加。
- 「位置有误？画出正确位置」：ol/interaction/Draw 多边形（与 App 新增地块同款交互），重绘为蓝色草稿，抽屉填理由后提交。
- 后端新增特殊纠错项 `__parcel_location__`（target=survey_dk_result/parcel_uid）：new_value = EPSG:4326 GeoJSON Polygon，
  校验 Polygon 类型 + 首环 ≥4 点 + 总点数 ≤1000；越权闸复用 dkbm 归属链（与 parcel-geom 同一判据）。
- 只留痕不改库：调查员在承包方弹窗横幅看到（"已手工处理"闭环），在地块调查模块修正图形。
