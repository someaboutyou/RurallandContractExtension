import http from "./http";

/** 打印模板母版清单（管理页左侧面板，含各条目区域变体数）。 */
export function fetchPrintTemplates() {
  return http.get("/contract-templates");
}

export function fetchContractTemplate(templateKey = "contract", regionCode) {
  return http.get(`/contract-templates/${templateKey}`, {
    params: regionCode ? { regionCode } : undefined,
  });
}

export function updateContractTemplate(templateKey = "contract", payload) {
  return http.put(`/contract-templates/${templateKey}`, payload);
}

export function previewContractTemplate(templateKey = "contract", payload) {
  return http.post(`/contract-templates/${templateKey}/preview`, payload);
}

/** 下载「无内容数据」的空白 Word（模板以空白上下文渲染 → docx）。
 * regionCode 给定时按「镇 → 县 → 默认」变体链解析母版。 */
export function downloadBlankTemplateWord(templateKey, regionCode) {
  return http.get(`/contract-templates/${templateKey}/blank-word`, {
    params: regionCode ? { regionCode } : undefined,
    responseType: "blob",
    timeout: 120000,
  });
}

/** 全部区域变体清单。 */
export function fetchTemplateOverrides() {
  return http.get("/contract-templates/overrides");
}

/** 保存（新建/覆盖）区域变体：镇/县行政区代码 + 模板 key。 */
export function saveTemplateOverride(templateKey, regionCode, payload) {
  return http.put(`/contract-templates/${templateKey}/override`, payload, {
    params: { regionCode },
  });
}

/** 删除区域变体（该区域回落上级/默认母版）。 */
export function deleteTemplateOverride(templateKey, regionCode) {
  return http.delete(`/contract-templates/${templateKey}/override`, {
    params: { regionCode },
  });
}
