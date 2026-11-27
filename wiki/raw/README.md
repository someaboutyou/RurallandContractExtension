# raw/ — 原始材料层（只读，唯一事实来源）

规则（见 `../SCHEMA.md`）：

- 本目录文件**不可变**：wiki 与 raw 冲突时以 raw 为准。
- 每份快照头部注明：生成日期、生成命令（可重跑再生成，但不手改）。
- 放什么：前后端路由清单、OpenAPI 导出、字典码表导出、规范文件（NY/T 2539）、
  参考系统（YuLinTuLandDelayTool）的业务口径摘录、必填闸门定义。

现有快照：

| 文件 | 内容 | 生成于 |
|---|---|---|
| `backend-routes.md` | 后端全部路由注册（module → prefix） | 2026-11-19 |
| `frontend-routes.md` | 前端全部路由 path | 2026-11-19 |

再生成命令：

```bash
grep -nE "include_router" backend/app/api/router.py > raw/backend-routes.md
grep -nE "path: " frontend/src/router/index.js > raw/frontend-routes.md
```
