"""服务器影像库接口：浏览器端「叠加TIF」可选的服务器侧 GeoTIFF。

权限口径：
- 列表：登录即可。
- 上传 / 删除 / 重扫：layers.manage。
- 文件下载：免鉴权——geotiff.js 的 Range 请求无法附带 Authorization 头
  （ol GeoTIFF 源不透传自定义 headers），与 /geoserver 静态资源同口径。
"""

from pathlib import Path
import re

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db, require_permission
from app.models.tif_imagery import TifImagery
from app.models.user import User
from app.schemas.response import ApiResponse
from app.schemas.tif_imagery import TifImageryRead, TifImageryScanResult
from app.services import tif_imagery_service

router = APIRouter()

_STREAM_CHUNK = 1024 * 1024


@router.get("", response_model=ApiResponse[list[TifImageryRead]])
def list_imagery(
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """影像列表（顺带自动扫描影像目录：新文件登记、已删文件清记录）。"""
    return {"data": tif_imagery_service.list_imagery(db)}


@router.post("/refresh", response_model=ApiResponse[TifImageryScanResult])
def refresh_imagery(
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("layers.manage")),
):
    """强制重扫影像目录（也用于控制中心把文件拷入目录后的登记）。"""
    return {"data": tif_imagery_service.scan_directory(db, uploaded_by=user.username)}


@router.post("/upload", response_model=ApiResponse[TifImageryRead], status_code=status.HTTP_201_CREATED)
def upload_imagery(
    file: UploadFile,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("layers.manage")),
):
    """上传本地 TIF 到服务器影像库（流式落盘，不整体占用内存）。"""
    original_name = Path(file.filename or "").name
    if not original_name.lower().endswith((".tif", ".tiff")):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="仅支持 .tif/.tiff 文件")
    try:
        row = tif_imagery_service.save_upload(db, original_name, file.file, uploaded_by=user.username)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return {"data": row}


@router.delete("/{imagery_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_imagery(
    imagery_id: int,
    db: Session = Depends(get_db),
    _: User = Depends(require_permission("layers.manage")),
):
    """删除影像图层。"""
    try:
        tif_imagery_service.delete_imagery(db, imagery_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="影像不存在") from exc
    return None


@router.get("/{imagery_id}/file")
def download_imagery(
    imagery_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    """影像文件（支持 HTTP Range，geotiff.js 按视口分块拉取）。

    免鉴权：文件名带 uuid 前缀不可枚举，影像数据本身不涉密，
    与 /geoserver 瓦片服务同口径；换取 ol GeoTIFF 源可直接按 URL 加载。
    """
    row = db.get(TifImagery, imagery_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="影像不存在")
    path = tif_imagery_service.imagery_dir() / row.filename
    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="影像文件已不存在，请刷新列表")
    return _partial_file_response(path, request)


_RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)$")


def _partial_file_response(path: Path, request):
    """支持 HTTP Range 的文件响应。

    geotiff.js 按 Range 分块拉取影像数据；starlette 0.38 的 FileResponse 不处理
    Range（实测返回 200 全量），这里手写单段 Range：206 / 416，无 Range 头时 200 全量。
    """
    size = path.stat().st_size
    base_headers = {"Accept-Ranges": "bytes", "Content-Disposition": f'inline; filename="{path.name}"'}
    match = _RANGE_RE.match((request.headers.get("range") or "").strip())
    if not match:
        return _full_file_stream(path, size, base_headers)

    raw_start, raw_end = match.group(1), match.group(2)
    if raw_start == "" and raw_end == "":
        return _full_file_stream(path, size, base_headers)
    if raw_start == "":
        # 后缀语义：bytes=-N → 最后 N 字节
        length = int(raw_end)
        if length == 0:
            return _range_invalid(size, base_headers)
        start = max(size - length, 0)
        end = size - 1
    else:
        start = int(raw_start)
        end = min(int(raw_end), size - 1) if raw_end != "" else size - 1
        if start >= size or start > end:
            return _range_invalid(size, base_headers)

    content_length = end - start + 1
    headers = {
        **base_headers,
        "Content-Range": f"bytes {start}-{end}/{size}",
        "Content-Length": str(content_length),
    }

    def chunk_iter():
        with path.open("rb") as fh:
            fh.seek(start)
            remaining = content_length
            while remaining > 0:
                chunk = fh.read(min(_STREAM_CHUNK, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    return StreamingResponse(chunk_iter(), status_code=status.HTTP_206_PARTIAL_CONTENT,
                             media_type="image/tiff", headers=headers)


def _full_file_stream(path: Path, size: int, base_headers: dict):
    headers = {**base_headers, "Content-Length": str(size)}

    def chunk_iter():
        with path.open("rb") as fh:
            while chunk := fh.read(_STREAM_CHUNK):
                yield chunk

    return StreamingResponse(chunk_iter(), media_type="image/tiff", headers=headers)


def _range_invalid(size: int, base_headers: dict):
    from fastapi import Response as FastAPIResponse

    return FastAPIResponse(
        status_code=status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE,
        headers={**base_headers, "Content-Range": f"bytes */{size}"},
    )
