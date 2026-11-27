---
kind: sop
route: /data-imports
component: DataImportView
---

# SOP：帮我上传数据（聊天框附件 → 导入批次）

## 触发场景
用户在聊天框附文件并说"帮我上传数据 / 上传这些数据"。

## 前置判断（编排层，不进 steps）
- 会话附件为空 → 直接回复要文件，不派任务单。
- 附件不是 ZIP → 回复格式要求（GDB 包：含 .gdb 目录的 ZIP；国标包：权属 .mdb + 矢量 .shp 的 ZIP），不派任务单。
- 用户没说目标区域 → 编排层无法填"区域代码"，**必须先 ask_user**（走 chat 回复，不是 steps）。

## 默认值规则（编排层生成，写进 steps）
- 导入名称 = `{用户提到的区域或村名}{yyyy年MM月}数据导入`（例：泗洪县2026年11月数据导入）。
  **必须 ask_user 确认后才用**；用户没提区域名则整条默认值不成立，转人工询问。
- 数据提供单位：默认留空。
- 数据格式：附件名含 `gdb`（不分大小写）→ gdb，否则 gb_package。

## steps 模板（request_gui_task 的 steps 数组）

```json
[
  {"action": "click", "target": "新建导入批次"},
  {"action": "fill", "target": "例如：存量承包方数据导入", "value": "<确认后的导入名称>"},
  {"action": "fill", "target": "请选择导入区域", "value": "<用户确认的区域>"},
  {"action": "ask_user", "question": "批次名用『<默认名>』、区域『<区域>』，数据提供单位留空，可以吗？"},
  {"action": "click", "target": "保存"},
  {"action": "click", "target": "上传数据"},
  {"action": "click", "target": "<数据格式对应的单选项：GDB 数据包 / 国标数据包>"},
  {"action": "upload", "target": "GDB ZIP 文件", "file_names": ["<附件名>"]},
  {"action": "wait", "ms": 1500},
  {"action": "verify", "target": "状态", "expect_contains": "成功"}
]
```

- target 优先用 placeholder（fill）/可见文字（click）；上传对话框的文件控件 label 是
  `GDB ZIP 文件` 或 `国标包 ZIP 文件`（按数据格式二选一）。
- 若系统弹出**区域占用冲突**弹框 → 追加 `ask_user`（继续导入 / 取消），用户答完再继续。

## 失败回退
执行器任一步失败 → 前端自动回退 PageAgent 直连，指令用下面这句：
"在数据导入页新建导入批次：名称『{名}』、区域『{区}』，保存后在该批次行内点『上传数据』，
选{格式}，上传附件 {文件}，提交。"

## 收尾（结果回传编排层后总结）
- 成功：告知批次号（页面批次表格「导入批次号」列）与行数结果。
- 失败：给出人工操作指引（按上面回退指令的路径手做），并提示可点「失败行」下载失败明细。
