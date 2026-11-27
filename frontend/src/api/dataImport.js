import http from "./http";

export function fetchImportBatches(params) {
  return http.get("/data-imports", { params });
}

export function createImportBatch(payload) {
  return http.post("/data-imports", payload);
}

export function downloadImportTemplate(fileType) {
  return http.get(`/data-imports/templates/${fileType}`, { responseType: "blob" });
}

export function downloadImportFieldNotes(fileType) {
  return http.get(`/data-imports/templates/${fileType}/field-notes`, { responseType: "blob" });
}

export function uploadImportFile(batchId, fileType, formData) {
  return http.post(`/data-imports/${batchId}/files`, formData, {
    params: { fileType },
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 60000,
  });
}

export function uploadImportArchive(batchId, formData) {
  return http.post(`/data-imports/${batchId}/archive`, formData, {
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 60000,
  });
}

export function uploadImportGdb(batchId, formData) {
  return http.post(`/data-imports/${batchId}/gdb`, formData, {
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 300000,
  });
}

export function uploadImportGbPackage(batchId, formData) {
  return http.post(`/data-imports/${batchId}/package`, formData, {
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 300000,
  });
}

// 确认后导入（区域冲突确认 / 非标准包发现清单确认），kind 区分 GDB / 国标包
export function confirmImportPackage(batchId, storedFile, kind = "gb_package") {
  return http.post(`/data-imports/${batchId}/package/confirm`, { storedFile, kind });
}

export function fetchImportProgress(batchId) {
  return http.get(`/data-imports/${batchId}/progress`);
}

export function cancelImport(batchId) {
  return http.post(`/data-imports/${batchId}/cancel`);
}

export function rollbackImport(batchId) {
  return http.post(`/data-imports/${batchId}/rollback`);
}

export function fetchImportRows(batchId, params) {
  return http.get(`/data-imports/${batchId}/rows`, { params });
}

export function downloadFailedImportRows(batchId) {
  return http.get(`/data-imports/${batchId}/failed-rows.csv`, { responseType: "blob" });
}

export function reimportImportRow(batchId, rowId, data) {
  return http.post(`/data-imports/${batchId}/rows/${rowId}/reimport`, { data });
}

export function reimportRowsBatch(batchId, rowIds) {
  return http.post(`/data-imports/${batchId}/rows/reimport-batch`, { data: { rowIds } });
}
