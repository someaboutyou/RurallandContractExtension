from fastapi import APIRouter

from app.api.v1.endpoints import (
    app_updates,
    auth,
    contract_template,
    contractor,
    copilot,
    data_center,
    data_export,
    data_import,
    dashboard,
    dictionary,
    gis,
    issuer,
    land_parcel,
    license,
    llm_proxy,
    map_layer,
    permission,
    public_farmer,
    raster_publish,
    region,
    request_attachment_template,
    request_case,
    request_workflow_mapping,
    role,
    survey,
    survey_template,
    system,
    tenant,
    user,
    workflow_definition,
    tif_imagery,
)

api_router = APIRouter()
api_router.include_router(app_updates.router, prefix="/app-updates", tags=["AppUpdates"])
# ⛔ 农户门户（免登录）：鉴权口径见 docs/farmer_portal_design.md 第二节。
#    license 中间件白名单【不放行】本前缀——授权失效则门户整体不可用。
api_router.include_router(public_farmer.router, prefix="/public/farmer", tags=["FarmerPortal"])
# 调查端纠错处理（登录态 + contractors 权限位）
api_router.include_router(public_farmer.admin_router, prefix="/farmer-corrections", tags=["FarmerCorrections"])
api_router.include_router(auth.router, prefix="/auth", tags=["Auth"])
api_router.include_router(contract_template.router, prefix="/contract-templates", tags=["ContractTemplates"])
api_router.include_router(contractor.router, prefix="/contractors", tags=["Contractors"])
api_router.include_router(copilot.router, prefix="/copilot", tags=["Copilot"])
api_router.include_router(data_export.router, prefix="/data-exports", tags=["DataExports"])
api_router.include_router(data_center.router, prefix="/data-center", tags=["DataCenter"])
api_router.include_router(land_parcel.router, prefix="/contractors", tags=["Contractors"])
api_router.include_router(data_import.router, prefix="/data-imports", tags=["DataImports"])
api_router.include_router(dashboard.router, prefix="/dashboard", tags=["Dashboard"])
api_router.include_router(dictionary.router, prefix="/dictionaries", tags=["Dictionaries"])
api_router.include_router(gis.router, prefix="/gis", tags=["GIS"])
api_router.include_router(license.router, prefix="/license", tags=["License"])
api_router.include_router(llm_proxy.router, prefix="/llm", tags=["LLM"])
api_router.include_router(region.router, prefix="/regions", tags=["Regions"])
api_router.include_router(permission.router, prefix="/permissions", tags=["Permissions"])
api_router.include_router(map_layer.router, prefix="/map-layers", tags=["MapLayers"])
api_router.include_router(raster_publish.router, prefix="/raster-publish", tags=["RasterPublish"])
api_router.include_router(role.router, prefix="/roles", tags=["Roles"])
api_router.include_router(tenant.router, prefix="/tenants", tags=["Tenants"])
api_router.include_router(user.router, prefix="/users", tags=["Users"])
api_router.include_router(issuer.router, prefix="/issuers", tags=["Issuers"])
api_router.include_router(request_attachment_template.router, prefix="/request-attachment-templates", tags=["RequestAttachmentTemplates"])
api_router.include_router(request_case.router, prefix="/requests", tags=["Requests"])
api_router.include_router(request_workflow_mapping.router, prefix="/request-workflow-mappings", tags=["RequestWorkflowMappings"])
api_router.include_router(survey.router, prefix="/surveys", tags=["Surveys"])
api_router.include_router(survey_template.router, prefix="/survey-templates", tags=["SurveyTemplates"])
api_router.include_router(system.router, prefix="/system", tags=["System"])
api_router.include_router(tif_imagery.router, prefix="/tif-imagery", tags=["TifImagery"])
api_router.include_router(workflow_definition.router, prefix="/workflow-definitions", tags=["WorkflowDefinitions"])
