import http from "./http";

/** 服务器影像库（叠加TIF 可选的服务器侧 GeoTIFF）。 */

export function fetchTifImageryList() {
  return http.get("/tif-imagery");
}

export function uploadTifImagery(file, onProgress) {
  const form = new FormData();
  form.append("file", file);
  return http.post("/tif-imagery/upload", form, {
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 0,
    onUploadProgress: onProgress,
  });
}

export function deleteTifImagery(id) {
  return http.delete(`/tif-imagery/${id}`);
}

export function refreshTifImagery() {
  return http.post("/tif-imagery/refresh");
}

/** 影像文件的免鉴权下载地址（ol GeoTIFF 源按 URL + Range 加载）。 */
export function tifImageryFileUrl(id) {
  return `/api/v1/tif-imagery/${id}/file`;
}
