# -*- coding: utf-8 -*-
"""服务端身份证 OCR（RapidOCR / PP-OCRv3，与 Android 端同款模型）。

部署与运行约束：

- **离线**：模型随 rapidocr_onnxruntime 包内置，无外网依赖。
- **CPU 满载**：单张 1~3 秒，后端是单进程 uvicorn —— 端点必须写成同步 ``def``
  （FastAPI 丢线程池），并且全局并发闸 ``_OCR_SEMAPHORE`` 限 2，超出的请求
  直接拒绝（"稍后再试"），防止农户高峰把接口拖死。
- **不落盘**：图片只在内存解码 → 识别 → 丢弃。任何日志都不得包含图片或证号明文。
- 识别质量前置验证：runtime/.state/_idcard_ocr_probe.py（合成证件 0.99+ 置信度，
  姓名与 18 位号码均正确抽出）。

字段抽取口径（与端侧 frontend/src/mobile/ocr/parser.js 一致的版式规则思路，
但服务端只关心两件事）：

- **证号**：正则抽 18 位 + GB11643 校验位复核。号码行在最底部，多候选时取
  位置最靠下的一条。证号是找户的唯一键，必须有校验位兜底。
- **姓名**：尽力抽取，仅用于确认页展示「姜*」和人工核对——匹配只按证号，
  姓名识别失败不阻断（避免因 OCR 字形误差把真人拦在门外）。
"""

from __future__ import annotations

import io
import re
import threading
from dataclasses import dataclass, field

from PIL import Image, ImageFilter, ImageOps

#: 全局并发闸：OCR 是 CPU 密集操作，单进程内最多同时跑 2 张
_OCR_SEMAPHORE = threading.BoundedSemaphore(2)
_INIT_LOCK = threading.Lock()
_ENGINE = None

#: 解码后的位图上限（防 image bomb：一张 20000px 的图直接把内存吃穿）
_MAX_PIXELS = 4096 * 4096
_MAX_UPLOAD_BYTES = 5 * 1024 * 1024
_ALLOWED_TYPES = {"image/jpeg", "image/png"}

_ID_NO_RE = re.compile(r"(?<!\d)(\d{17}[\dXx])(?!\d)")
_NAME_LABEL_RE = re.compile(r"姓\s*名")
# 标签被 OCR 拆行/误读的兜底：连续 2~4 个汉字且后面不是数字串
_NAME_FALLBACK_RE = re.compile(r"^[\u4e00-\u9fa5·]{2,4}$")

_CHECK_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_CHECK_CODES = "10X98765432"


class OcrInputError(ValueError):
    """输入不合法（大小/类型/解码失败）——端点转 400。"""


class OcrBusyError(RuntimeError):
    """并发已满——端点转 429，文案与"未识别"一致不透露内部状态。"""


class OcrFailedError(RuntimeError):
    """没认出有效证号——端点转统一文案（防枚举），仅 reason 落审计。"""


class OcrQualityError(RuntimeError):
    """拍摄质量问题（太暗/太小/模糊）——在跑 OCR 引擎之前就拦下。

    与 OcrFailedError 的区别：这类失败原因明确可指导用户改善（开灯、拿近、
    持稳），所以端点给**具体文案**而不是统一文案——只描述图像属性，
    不涉及库里有没有这户，无枚举风险。
    """

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason
        self.message = message


#: 质量阈值（2026-11-28 按合成证件与正常拍照样本标定；宁可放过不可误拦）
_QUALITY_MIN_SIDE = 400          # 证件最短边不足 → 用户离太远
_QUALITY_DARK_MEAN = 60          # 全图平均亮度（0-255）过低 → 环境太暗
_QUALITY_BLUR_STDDEV = 15.0      # 640 工作分辨率下边缘 std：清晰~21.7、模糊~12.3（标定值；误拦多时看 logs 里 quality:too_blur 占比调低）


def validate_upload(content_type: str | None, data: bytes) -> None:
    if not data or len(data) > _MAX_UPLOAD_BYTES:
        raise OcrInputError("图片大小不符合要求")
    if content_type not in _ALLOWED_TYPES:
        raise OcrInputError("仅支持 jpg/png 图片")
    # 魔数复核（不信 Content-Type）
    if not (data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n"):
        raise OcrInputError("仅支持 jpg/png 图片")


def validate_id_no(id_no: str) -> bool:
    """GB11643 校验位。18 位证号是找户唯一键，必须复核。"""
    if len(id_no) != 18:
        return False
    body = id_no[:17]
    if not body.isdigit():
        return False
    total = sum(int(ch) * w for ch, w in zip(body, _CHECK_WEIGHTS))
    expected = _CHECK_CODES[total % 11]
    return id_no[17].upper() == expected


@dataclass
class IdCardResult:
    id_no: str
    name: str = ""
    line_count: int = 0
    elapsed_ms: int = 0
    warnings: list[str] = field(default_factory=list)


def _get_engine():
    global _ENGINE
    if _ENGINE is None:
        with _INIT_LOCK:
            if _ENGINE is None:
                from rapidocr_onnxruntime import RapidOCR

                _ENGINE = RapidOCR()
    return _ENGINE


def _decode(data: bytes) -> Image.Image:
    try:
        img = Image.open(io.BytesIO(data))
        img = ImageOps.exif_transpose(img)  # 手机拍摄带 EXIF 方向
    except Exception as exc:  # noqa: BLE001
        raise OcrInputError("图片无法解码") from exc
    if img.width * img.height > _MAX_PIXELS:
        raise OcrInputError("图片尺寸过大")
    return img.convert("RGB")


def _extract_id_no(lines: list[dict]) -> str:
    """18 位证号：优先校验位通过且位置最靠下的候选（号码行在证件最底部）。"""
    candidates: list[tuple[float, str]] = []
    for line in lines:
        for match in _ID_NO_RE.finditer(line["text"]):
            no = match.group(1).upper()
            candidates.append((line["bottom"], no))
    if not candidates:
        return ""
    valid = [c for c in candidates if validate_id_no(c[1])]
    pool = valid if valid else candidates
    pool.sort(key=lambda item: item[0], reverse=True)
    return pool[0][1]


def _extract_name(lines: list[dict]) -> str:
    """姓名标签行的右侧 / 正下方。与端侧 parser.js 同一套版式规则。"""
    for line in lines:
        text = line["text"]
        m = _NAME_LABEL_RE.search(text)
        if not m:
            continue
        tail = text[m.end():]
        tail = tail.lstrip("：: ")
        if len(tail) >= 2 and not _ID_NO_RE.search(tail):
            return tail[:4]
        # 同一行水平右侧（同 y 带、x 大于标签行）
        for other in lines:
            if other is line:
                continue
            same_band = abs(other["top"] - line["top"]) <= max(12, line["height"] / 2)
            right_side = other["left"] >= line["left"] + line["width"] - 8
            if same_band and right_side:
                candidate = other["text"].strip()
                if 2 <= len(candidate) <= 4 and _NAME_FALLBACK_RE.match(candidate):
                    return candidate
        # 正下方（姓名标签行 y + 行高以内）
        for other in lines:
            if other is line:
                continue
            below = 0 < other["top"] - line["top"] <= line["height"] * 1.6
            left_aligned = abs(other["left"] - line["left"]) <= 40
            if below and left_aligned:
                candidate = other["text"].strip()
                if 2 <= len(candidate) <= 4 and _NAME_FALLBACK_RE.match(candidate):
                    return candidate
    return ""


def assess_quality(img: Image.Image) -> None:
    """拍摄质量预检：只查“用户能自己修”的问题，全部不通过则抛 OcrQualityError。

    逐项放行（任一达标即认为可跑 OCR）——预检是省 CPU、给好提示用的，
    不能替 OCR 做判断：预检通过 ≠ 识别一定成功。
    """
    if min(img.width, img.height) < _QUALITY_MIN_SIDE:
        raise OcrQualityError("too_small", "照片里证件太小，请拿近一点再拍")
    gray = img.convert("L").resize((64, 64))
    mean = sum(gray.getdata()) / (64 * 64)
    if mean < _QUALITY_DARK_MEAN:
        raise OcrQualityError("too_dark", "光线太暗，请到明亮处或开闪光灯再拍")
    # ⛔ 必须在工作分辨率 640 测边缘：缩到 256 会把模糊差异低通抹平（实测
    # 256 下清晰/模糊分离度不足）。640 下清晰 ~21.7、模糊 ~12.3（2026-11-28 标定）
    work = img.convert("L")
    if max(work.size) > 640:
        sc = 640 / max(work.size)
        work = work.resize((int(work.width * sc), int(work.height * sc)))
    edges = work.filter(ImageFilter.FIND_EDGES)
    data_list = list(edges.getdata())
    mean_e = sum(data_list) / len(data_list)
    std = (sum((v - mean_e) ** 2 for v in data_list) / len(data_list)) ** 0.5
    if std < _QUALITY_BLUR_STDDEV:
        raise OcrQualityError("too_blur", "照片模糊，请持稳手机、对焦后再拍")


def _run_ocr_once(engine, img: Image.Image) -> tuple[list[dict], str, str]:
    """跑一轮 OCR 并抽取。返回 (lines, id_no, name)；证号未抽出/校验位不过时为空串。"""
    raw, _elapse = engine(img)
    lines = _normalize_lines(raw)
    id_no = ""
    if len(lines) >= 3:
        id_no = _extract_id_no(lines)
        if id_no and not validate_id_no(id_no):
            # 校验位不过视为没认对（反光/缺角/误识），继续尝试其他方向
            id_no = ""
    return lines, id_no, (_extract_name(lines) if id_no else "")


def recognize_id_card(data: bytes, content_type: str | None = None) -> IdCardResult:
    """识别身份证人像面。失败抛 OcrInputError / OcrBusyError / OcrFailedError。

    方向兜底：竖拍（横卡竖图）时 OCR 直排认不出号码行——原图失败后自动按
    90/180/270° 旋转重试，任一方向抽出合法证号即采用（2026-11-28 用户实测
    竖拍必失败后加的兜底）。代价是最坏 4 次 OCR（约 4~12 秒 CPU），仅在
    原图失败时触发，正常横拍路径不受影响。
    """
    validate_upload(content_type, data)
    if not _OCR_SEMAPHORE.acquire(blocking=False):
        raise OcrBusyError("识别通道繁忙")
    try:
        import time

        img = _decode(data)
        assess_quality(img)  # 质量预检：不合格直接拒，不浪费 1~3 秒的 OCR CPU
        started = time.monotonic()
        engine = _get_engine()

        # 第 0 轮：原图（EXIF 方向已在 _decode 里矫正）
        best_lines, id_no, name = _run_ocr_once(engine, img)
        rotated_used = False
        if not id_no:
            # 旋转兜底：任一方向认出合法证号即用
            for angle in (90, 180, 270):
                rotated = img.rotate(angle, expand=True)
                lines_r, id_no_r, name_r = _run_ocr_once(engine, rotated)
                if id_no_r:
                    best_lines, id_no, name = lines_r, id_no_r, name_r
                    rotated_used = True
                    break

        elapsed_ms = int((time.monotonic() - started) * 1000)
        if len(best_lines) < 3:
            raise OcrFailedError("未识别出证件内容")
        if not id_no:
            raise OcrFailedError("未识别到公民身份号码")
        result = IdCardResult(
            id_no=id_no,
            name=name,
            line_count=len(best_lines),
            elapsed_ms=elapsed_ms,
        )
        if rotated_used:
            result.warnings.append("证件为竖拍，已自动旋转识别")
        if not result.name:
            result.warnings.append("姓名未识别，请在确认页核对")
        return result
    finally:
        _OCR_SEMAPHORE.release()


def _normalize_lines(raw) -> list[dict]:
    """rapidocr 返回 [[box, text, score], ...] → 按阅读序排好的行字典。

    ⛔ 返回顺序不保证是阅读顺序，必须按 top 排序后再交给抽取逻辑。
    """
    lines: list[dict] = []
    for item in raw or []:
        try:
            box, text, score = item[0], str(item[1]), float(item[2])
        except (TypeError, ValueError, IndexError):
            continue
        if score < 0.35 or not text.strip():
            continue
        xs = [pt[0] for pt in box]
        ys = [pt[1] for pt in box]
        lines.append(
            {
                "text": text.strip(),
                "score": score,
                "left": min(xs),
                "top": min(ys),
                "right": max(xs),
                "bottom": max(ys),
                "width": max(xs) - min(xs),
                "height": max(ys) - min(ys),
            }
        )
    lines.sort(key=lambda item: (item["top"], item["left"]))
    return lines
