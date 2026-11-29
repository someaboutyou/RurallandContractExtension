import http from "./http";

/** 调查表模板清单。 */
export function fetchSurveyTemplates() {
  return http.get("/survey-templates");
}

/** 按 key 下载模板（.xlt / .dot）。 */
export function downloadSurveyTemplate(templateKey) {
  return http.get(`/survey-templates/${templateKey}`, {
    responseType: "blob",
    timeout: 120000,
  });
}

/**
 * 下载农户扫码海报 Word。
 * 二维码由前端 canvas 生成（后端无二维码库），payload = { url, qrDataUrl }，
 * url 为字典 app_download 拼出的外网门户地址（http://ip:port/p）。
 */
export function downloadFarmerPosterWord(payload) {
  return http.post("/survey-templates/farmer-qr-poster", payload, {
    responseType: "blob",
    timeout: 120000,
  });
}
