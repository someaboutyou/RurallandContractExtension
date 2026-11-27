# -*- coding: utf-8 -*-
"""服务器影像库服务：上传 / 目录扫描登记 / 元信息解析 / 删除。

文件目录：STORAGE_DIR / tif_imagery /（backend/storage，不在 runtime/data 下，
不会被控制中心「清空数据」误删）。

元信息解析用 bundled Python 自带 rasterio。⛔ PROJ_LIB 坑（2026-11-24 实锤）：
bundled GDAL 的 PROJ 可能指向 PostGIS 的旧 proj.db，CRS 识别不出 EPSG 码，
必须在 import rasterio 之前把 PROJ_LIB/GDAL_DATA 指回 rasterio 自带数据，
否则上传登记的影像 epsg 为空、前端报「坐标系（未知）无法识别」。
"""

import re
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.tif_imagery import TifImagery
from app.paths import STORAGE_DIR

IMAGERY_DIR = STORAGE_DIR / "tif_imagery"
ALLOWED_SUFFIXES = {".tif", ".tiff"}
MAX_UPLOAD_BYTES = 5 * 1024 * 1024 * 1024  # 5GB

_metadata_reader = None
_metadata_reader_ready = False


def _get_metadata_reader():
    """懒加载 rasterio 元信息读取器（返回 None = 环境缺 rasterio，元信息降级为空）。

    ⛔ PROJ_LIB 必须在 import rasterio 之前设置（见模块 docstring）。
    """
    global _metadata_reader, _metadata_reader_ready
    if _metadata_reader_ready:
        return _metadata_reader
    _metadata_reader_ready = True
    try:
        import os

        import rasterio  # noqa: F401  (延迟 import 前先修 PROJ 数据目录)

        pkg_dir = Path(rasterio.__file__).resolve().parent
        for env_key, sub_dir in (("PROJ_LIB", "proj_data"), ("PROJ_DATA", "proj_data"), ("GDAL_DATA", "gdal_data")):
            candidate = pkg_dir / sub_dir
            if candidate.is_dir():
                os.environ[env_key] = str(candidate)

        def read_metadata(path: Path) -> dict:
            with rasterio.open(path) as src:
                epsg = src.crs.to_epsg() if src.crs else None
                levels = src.overviews(1) if src.count else []
                return {
                    "width": src.width,
                    "height": src.height,
                    "epsg": int(epsg) if epsg else None,
                    "overview_levels": ",".join(str(v) for v in levels) or None,
                }

        _metadata_reader = read_metadata
    except Exception:  # noqa: BLE001  (缺 rasterio 时降级，不阻断上传)
        _metadata_reader = None
    return _metadata_reader


def imagery_dir() -> Path:
    IMAGERY_DIR.mkdir(parents=True, exist_ok=True)
    return IMAGERY_DIR


def _unique_filename(original_name: str) -> str:
    suffix = Path(original_name).suffix.lower() or ".tif"
    stem = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", Path(original_name).stem).strip("_") or "imagery"
    return f"{uuid.uuid4().hex[:12]}_{stem}{suffix}"


def display_name(filename: str) -> str:
    return Path(filename).name


def _parse_row(row: TifImagery) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "sizeBytes": row.size_bytes,
        "epsg": row.epsg,
        "width": row.width,
        "height": row.height,
        "overviewLevels": row.overview_levels,
        "hasOverviews": bool(row.overview_levels),
        "uploadedBy": row.uploaded_by,
        "source": row.source,
        "createdAt": row.created_at,
    }


def register_file(db: Session, path: Path, *, source: str, uploaded_by: str | None) -> TifImagery:
    """把目录里的一个文件登记入库（幂等：filename 已存在则跳过）。"""
    existing = db.scalar(select(TifImagery).where(TifImagery.filename == path.name))
    if existing is not None:
        return existing
    reader = _get_metadata_reader()
    meta = {"width": None, "height": None, "epsg": None, "overview_levels": None}
    if reader is not None:
        try:
            meta = reader(path)
        except Exception:  # noqa: BLE001  (元信息解析失败不挡登记，前端加载时再报具体错)
            pass
    row = TifImagery(
        name=display_name(path.name),
        filename=path.name,
        size_bytes=path.stat().st_size,
        epsg=meta.get("epsg"),
        width=meta.get("width"),
        height=meta.get("height"),
        overview_levels=meta.get("overview_levels"),
        uploaded_by=uploaded_by,
        source=source,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def scan_directory(db: Session, *, uploaded_by: str | None = None) -> dict:
    """扫描影像目录：新文件登记入库，文件已删除的记录清理。

    控制中心「发布影像」只是把文件拷进目录，浏览器端刷新列表时由本方法收编。
    """
    directory = imagery_dir()
    registered, removed = [], []
    rows = db.scalars(select(TifImagery)).all()
    known = {row.filename: row for row in rows}
    for path in sorted(directory.iterdir()):
        if not path.is_file() or path.suffix.lower() not in ALLOWED_SUFFIXES:
            continue
        if path.name not in known:
            register_file(db, path, source="scan", uploaded_by=uploaded_by)
            registered.append(path.name)
    for row in rows:
        if not (directory / row.filename).is_file():
            db.delete(row)
            removed.append(row.name)
    db.commit()
    return {"registered": registered, "removed": removed}


def list_imagery(db: Session, *, auto_scan: bool = True) -> list[dict]:
    if auto_scan:
        scan_directory(db)
    rows = db.scalars(select(TifImagery).order_by(TifImagery.id.desc())).all()
    return [_parse_row(row) for row in rows]


def save_upload(db: Session, original_name: str, temp_file, *, uploaded_by: str | None) -> dict:
    """把上传的临时文件落盘并登记。temp_file 为可 read 的二进制文件对象。"""
    suffix = Path(original_name).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise ValueError("仅支持 .tif/.tiff 文件")
    directory = imagery_dir()
    filename = _unique_filename(original_name)
    target = directory / filename
    size = 0
    with target.open("wb") as out:
        while chunk := temp_file.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_UPLOAD_BYTES:
                out.close()
                target.unlink(missing_ok=True)
                raise ValueError("文件超过大小上限（5GB）")
            out.write(chunk)
    if size == 0:
        target.unlink(missing_ok=True)
        raise ValueError("上传内容为空")
    row = register_file(db, target, source="upload", uploaded_by=uploaded_by)
    return _parse_row(row)


def delete_imagery(db: Session, imagery_id: int) -> str:
    row = db.get(TifImagery, imagery_id)
    if row is None:
        raise LookupError("imagery not found")
    target = imagery_dir() / row.filename
    if target.is_file():
        target.unlink()
    db.delete(row)
    db.commit()
    return row.name
