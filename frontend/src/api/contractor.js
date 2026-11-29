import http from "./http";

export function fetchContractors(params) {
  return http.get("/contractors", { params });
}

export function fetchContractorDetail(code) {
  return http.get(`/contractors/${code}`);
}

// ---------------------------------------------------------------------------
// 农户纠错（登录态；农户侧免登录接口见 /public/farmer/*，勿混用）
// ---------------------------------------------------------------------------

/** 某户待处理的纠错建议（编辑弹窗批注数据源） */
export function fetchFarmerPendingCorrections(contractorUid) {
  return http.get("/farmer-corrections", { params: { contractorUid } });
}

/**
 * 调查员处理纠错。
 * acceptIds：保存后整批提交，服务端按「当前库值 vs 建议值/原值」自动判定
 * （改了→采纳、没动→保持待处理）；rejectItems：显式驳回，必须带原因。
 */
export function resolveFarmerCorrections(payload) {
  return http.post("/farmer-corrections/resolve", payload);
}

/**
 * 批量打印地籍调查表：按筛选条件分页取承包方，服务端逐户渲染整套表。
 * 返回 `{ page, pageSize, total, contractorCount, hasMore, renderedHtml }`；
 * 一个村可达上千户，调用方需按页取数、自行拼接到同一个打印窗口。
 */
export function printCadastralSurveys(params) {
  return http.get("/contractors/cadastral-survey", {
    params,
    // 一页 50 户的整套表格渲染可能耗时数十秒。
    timeout: 300000,
  });
}

/**
 * 批量导出《地籍调查表》Word：创建后台导出任务，立即返回 `{ taskId }`。
 * 之后用 `fetchCadastralExportProgress` 轮询进度，完成后用
 * `fetchCadastralExportArchive` 取 zip。
 */
export function startCadastralExport(payload) {
  return http.post("/contractors/cadastral-survey/export", payload);
}

export function fetchCadastralExportProgress(taskId) {
  return http.get(`/contractors/cadastral-survey/export/${taskId}`);
}

export function fetchCadastralExportArchive(taskId) {
  return http.get(`/contractors/cadastral-survey/export/${taskId}/download`, {
    responseType: "blob",
    timeout: 300000,
  });
}

/** 单户《地籍调查表》Word 下载，返回 blob 响应。 */
export function fetchCadastralSurveyDocx(code, params) {
  return http.get(`/contractors/${code}/cadastral-survey.docx`, {
    params,
    responseType: "blob",
    timeout: 300000,
  });
}

export function createContractor(payload) {
  return http.post("/contractors", payload);
}

export function updateContractor(code, payload) {
  return http.put(`/contractors/${code}`, payload);
}

export function deleteContractor(code) {
  return http.delete(`/contractors/${code}`);
}

// ── 摸底表（2026-10-09 礼泉试点）─────────────────────────────

/**
 * 批量导出摸底表 Word：payload = { sheetType, regionCode, regionLabel, ...filters }。
 * sheetType: "land-change" | "member-change"。复用地籍调查表的任务/进度/下载设施。
 */
export function startSurveySheetExport(payload) {
  return http.post("/contractors/survey-sheet/export", payload);
}

export function fetchSurveySheetExportProgress(taskId) {
  return http.get(`/contractors/survey-sheet/export/${taskId}`);
}

export function fetchSurveySheetExportArchive(taskId) {
  return http.get(`/contractors/survey-sheet/export/${taskId}/download`, {
    responseType: "blob",
    timeout: 300000,
  });
}

/** 单户摸底表 Word 下载，sheet: "land-change" | "member-change"。 */
export function fetchSurveySheetDocx(code, sheet) {
  const path = sheet === "land-change" ? "land-change-sheet.docx" : "member-change-sheet.docx";
  return http.get(`/contractors/${code}/${path}`, {
    responseType: "blob",
    timeout: 300000,
  });
}
