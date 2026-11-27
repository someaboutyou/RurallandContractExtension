# 后端路由注册快照（只读）

生成于 2026-11-19，来源 `backend/app/api/router.py`（grep include_router）。
端点全集 = 下表 prefix + 对应 endpoints 文件内 `@router.{method}("path")`。

```
/app-updates          ← app_updates
/auth                 ← auth
/contract-templates   ← contract_template
/contractors          ← contractor, land_parcel（两模块共用前缀）
/copilot              ← copilot
/data-exports         ← data_export
/data-center          ← data_center
/data-imports         ← data_import
/dashboard            ← dashboard
/dictionaries         ← dictionary
/gis                  ← gis
/license              ← license
/llm                  ← llm_proxy
/regions              ← region
/permissions          ← permission
/map-layers           ← map_layer
/raster-publish       ← raster_publish
/roles                ← role
/tenants              ← tenant
/users                ← user
/issuers              ← issuer
/request-attachment-templates ← request_attachment_template
/requests             ← request_case
/request-workflow-mappings    ← request_workflow_mapping
/surveys              ← survey
/survey-templates     ← survey_template
/system               ← system
/workflow-definitions ← workflow_definition
```
