"""图幅编号（公里格网）计算与地块级自动回写。

口径与 CS 版「承包台账-初始数据-图幅编号」一致（parcel_ops.initialize_image_numbers 同源）：
- 1:2000 → 1km 格网；1:1000 → 500m；1:500 → 250m；
- 默认 Y-X 顺序（CS `IsUseYX=false`）；
- 默认取图形顶点 + 外接矩形角点，`initial_all` 时对长边加密取点；
- 带带号的高斯投影（如 39,610,254）先去掉百万位带号再算公里格网。

自动生成钩子（图形写入处调用 `refresh_parcel_image_numbers`）：
- data_import.row_import.write_dk_geometries（批量导入）
- survey.parcel_geometry._write_survey_dk_geometry（录入绘图 / 新增 / 切割 / 快照还原）
"""

from __future__ import annotations

import json
import math

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from app.models.survey import SurveyDkResult

#: 比例尺 → (格网档位, 格网步长 m, 编号小数位)
_SCALE_PARAMS = {
    "1:2000": (0, 1000.0, 1),
    "1:1000": (1, 500.0, 1),
    "1:500": (2, 250.0, 2),
}

_CHUNK_SIZE = 200


def _normalize_x(value: float) -> float:
    # 数据采用带带号的高斯投影（如 39,610,254），CS 口径不含带号，先去掉百万位带号。
    if value >= 1_000_000:
        return value - math.floor(value / 1_000_000) * 1_000_000
    return value


def _geometry_rings(raw) -> tuple[list[list[tuple[float, float]]], list[list[tuple[float, float]]]]:
    """从 GeoJSON（str 或 dict）提取按环组织的采样点。

    返回 ``(rings, exteriors)``：rings 为全部环（加密采样用，环内闭合），
    exteriors 为各多边形的外环（外接矩形角点用：Polygon 取首环，
    MultiPolygon 取每个多边形的首环）。Point 两者同为单点。
    无有效几何返回空列表。按「环」组织而不是摊平：MultiPolygon 各环是
    独立闭合圈，摊平会让加密插值跨环连线、外接矩形角点落到图形之外（2026-12-04 修复）。
    """
    if raw is None:
        return [], []
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return [], []
    elif isinstance(raw, dict):
        data = raw
    else:
        return [], []
    if not isinstance(data, dict):
        return [], []
    geometry_type = data.get("type")
    coordinates = data.get("coordinates") or []

    def to_points(ring) -> list[tuple[float, float]]:
        return [
            (float(coordinate[0]), float(coordinate[1]))
            for coordinate in ring or []
            if isinstance(coordinate, (list, tuple)) and len(coordinate) >= 2
        ]

    if geometry_type == "Polygon":
        rings = [to_points(ring) for ring in coordinates]
        rings = [ring for ring in rings if ring]
        exteriors = [rings[0]] if rings else []
        return rings, exteriors
    if geometry_type == "MultiPolygon":
        rings: list[list[tuple[float, float]]] = []
        exteriors: list[list[tuple[float, float]]] = []
        for polygon in coordinates:
            polygon_rings = [to_points(ring) for ring in polygon or []]
            polygon_rings = [ring for ring in polygon_rings if ring]
            if not polygon_rings:
                continue
            rings.extend(polygon_rings)
            exteriors.append(polygon_rings[0])
        return rings, exteriors
    if geometry_type == "Point":
        # Point 的 coordinates 是 [x, y] 平铺数组，不是嵌套环。
        if (
            isinstance(coordinates, (list, tuple))
            and len(coordinates) >= 2
            and isinstance(coordinates[0], (int, float))
            and isinstance(coordinates[1], (int, float))
        ):
            point = [(float(coordinates[0]), float(coordinates[1]))]
            return [point], [point]
        return [], []
    return [], []


def compute_image_number(raw, scale: str = "1:2000", use_yx: bool = False, initial_all: bool = False) -> str | None:
    """按地块图形 GeoJSON 计算图幅编号串（多幅以「、」连接）；无有效几何返回 None。"""
    if scale not in _SCALE_PARAMS:
        raise ValueError(f"unsupported scale: {scale}")
    scale_index, step_m, decimals = _SCALE_PARAMS[scale]

    def grid_value(km: float) -> float:
        integer = math.floor(km)
        frac = km - integer
        if scale_index == 2:
            if frac <= 0.25:
                frac = 0.0
            elif frac <= 0.5:
                frac = 0.25
            elif frac <= 0.75:
                frac = 0.5
            else:
                frac = 0.75
        elif scale_index == 1:
            frac = 0.0 if frac <= 0.5 else 0.5
        else:
            frac = 0.0
        return integer + frac

    def sheet_code(point: tuple[float, float]) -> str:
        x_km = _normalize_x(point[0]) / 1000.0
        y_km = point[1] / 1000.0
        x_text = f"{grid_value(x_km):.{decimals}f}"
        y_text = f"{grid_value(y_km):.{decimals}f}"
        return f"{x_text}-{y_text}" if use_yx else f"{y_text}-{x_text}"

    def densify(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
        result: list[tuple[float, float]] = []
        count = len(points)
        for index, point in enumerate(points):
            result.append(point)
            nxt = points[(index + 1) % count]
            dx = nxt[0] - point[0]
            dy = nxt[1] - point[1]
            length = math.hypot(dx, dy)
            if length <= step_m:
                continue
            steps = int(length // step_m)
            for step_index in range(1, steps + 1):
                ratio = step_index * step_m / length
                if ratio < 1:
                    result.append((point[0] + dx * ratio, point[1] + dy * ratio))
        return result

    rings, exteriors = _geometry_rings(raw)
    if not rings:
        return None
    sample: list[tuple[float, float]] = []
    for ring in rings:
        # 加密按环内闭合进行（首尾相接），不跨环连线。
        sample.extend(densify(ring) if initial_all else ring)
    if not initial_all:
        # 外接矩形角点只取各多边形外环（与 CS「顶点 + 外接矩形角点」口径一致）；
        # 全局 bbox 角点对多部分地块可能落在图形之外产生幽灵图幅号。
        for ring in exteriors:
            xs = [point[0] for point in ring]
            ys = [point[1] for point in ring]
            sample.extend(
                [
                    (min(xs), min(ys)),
                    (max(xs), min(ys)),
                    (max(xs), max(ys)),
                    (min(xs), max(ys)),
                ]
            )
    codes: list[str] = []
    for point in sample:
        code = sheet_code(point)
        if code not in codes:
            codes.append(code)
    return "、".join(codes)


def refresh_parcel_image_numbers(db: Session, parcel_ids, mark_changed: bool = False) -> int:
    """对给定 survey_dk_result.id 重算并回写 image_number（不 commit，随调用方事务提交）。

    图形为空 → 清空 image_number（派生字段跟随图形）。
    默认不置 is_changed：导入/绘图路径的变更标记由业务操作自己负责，
    避免批量导入把全部地块误标为「变更」。
    返回实际发生变化的行数。
    """
    ids: list[int] = []
    for pid in parcel_ids or []:
        try:
            value = int(pid)
        except (TypeError, ValueError):
            continue
        if value not in ids:
            ids.append(value)
    if not ids:
        return 0
    updated = 0
    stmt = text(
        "SELECT id, ST_AsGeoJSON(geom, 15, 0) AS geojson "
        "FROM survey_dk_result WHERE id IN :ids"
    ).bindparams(bindparam("ids", expanding=True))
    for start in range(0, len(ids), _CHUNK_SIZE):
        chunk = ids[start : start + _CHUNK_SIZE]
        rows = db.execute(stmt, {"ids": chunk}).all()
        for row_id, geojson in rows:
            parcel = db.get(SurveyDkResult, row_id)
            if parcel is None:
                continue
            value = compute_image_number(geojson) if geojson else None
            if parcel.image_number != value:
                parcel.image_number = value
                if mark_changed:
                    parcel.is_changed = True
                updated += 1
    return updated
