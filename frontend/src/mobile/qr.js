/**
 * 二维码解码与「拍照识别」兜底（手机端「扫码填入服务器地址」用）。
 *
 * 主路径是 QrScanOverlay 的实时取景 + jsQR 逐帧解码（自动识别、自动结束）。
 * 本模块保留两种能力：
 * - decodeQrFromBlob：取景层/兜底路径共用的静态图解码；
 * - scanQrCode：摄像头打不开或用户点「拍照识别」时，调起原生相机拍一张再解码。
 *
 * 两者都是纯 JS + 已装好的 @capacitor/camera，**零原生改动**，随 Web 热更包发布。
 */

import { takePhoto } from "./native/camera";

/**
 * 调起相机拍一张（浏览器环境自动降级为文件选择），解码其中的二维码。
 * @returns {Promise<string|null>} 二维码文本；未识别到返回 null
 * @throws 用户取消拍照时抛 Error("未选择图片")，由调用方静默处理
 */
export async function scanQrCode() {
  const { blob } = await takePhoto({ source: "CAMERA", quality: 85, maxWidth: 1280 });
  return decodeQrFromBlob(blob);
}

/**
 * 从图片 Blob 中解码二维码文本。
 * @param {Blob} blob
 * @returns {Promise<string|null>}
 */
export async function decodeQrFromBlob(blob) {
  // 动态 import：jsqr ~40KB，只有真用到扫码时才进对应 chunk
  const jsQR = (await import("jsqr")).default;
  const bitmap = await createImageBitmap(blob);

  const canvas = document.createElement("canvas");
  canvas.width = bitmap.width;
  canvas.height = bitmap.height;
  const context = canvas.getContext("2d", { willReadFrequently: true });
  context.drawImage(bitmap, 0, 0);
  if (typeof bitmap.close === "function") {
    bitmap.close();
  }

  const imageData = context.getImageData(0, 0, canvas.width, canvas.height);
  const result = jsQR(imageData.data, imageData.width, imageData.height, {
    // 二维码内容是 URL，不会有反色场景；跳过反色尝试省一半解码时间
    inversionAttempts: "dontInvert",
  });
  return result?.data || null;
}
