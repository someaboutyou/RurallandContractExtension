import json
import logging
import math

from fastapi import HTTPException, status
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models.survey import (
    SurveyBatch,
    SurveyCbfBase,
    SurveyCbfResult,
    SurveyCbdkxxResult,
    SurveyDkResult,
)
from app.models.user import User
from app.core.crs import get_target_srid
from app.services.data_access_service import data_access_service

logger = logging.getLogger(__name__)

# 面积单位口径（2026-11-04 统一，全后端唯一换算系数）：
# 库内与所有 API 的 scmj / htmj / newScmj 一律为平方米（㎡）——与历史导入数据、
# 打印出件（sheet.py / contract_template_service.py ÷666.67）、NY/T 2539 导出同口径。
# 几何计算（ST_Area、切割二分）天然是 ㎡，仅"按面积切割"的目标面积入参需要 ㎡→亩 换算。
SQM_PER_MU = 666.6666667

# 共边吸附（Snap）绘制产生的细小缝合搭接不算重叠：
# 吸附顶点落在邻户边线上，但两吸附点之间画的是直弦，邻户边界中间的
# 转折点若未被逐个吸附，直弦会切入邻户内部形成零点几至几个平方的搭接面，
# ST_Touches 为假 → 被判重叠，导致"沿共边画一块新地必被拦"。
# 阈值默认 1 ㎡（约 0.0015 亩）；真实误画压盖通常远大于此。需要调整改这里。
PARCEL_OVERLAP_TOLERANCE_SQM = 1.0


class SurveyServiceParcelGeometryMixin:
    def validate_parcel_geometry(
        self,
        db: Session,
        batch_id: int,
        contractor_uid: str,
        payload: dict,
        current_user: User,
    ) -> dict:
        logger.info(
            "survey.validate_parcel_geometry start batch_id=%s contractor_uid=%s payload_geometry_type=%s local_parcel_count=%s",
            batch_id,
            contractor_uid,
            payload.get("geometry", {}).get("type") if isinstance(payload.get("geometry"), dict) else None,
            len(payload.get("localParcels") or []),
        )
        batch = self._ensure_batch(db, batch_id)
        if batch.status == "finished":
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid operation")
        result = self._get_result(db, batch_id, contractor_uid)
        if result.survey_status == "confirmed" or getattr(result, "is_locked", False):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid operation")
        data_access_service.ensure_code_in_scope(current_user, result.cbfbm, detail="out of scope")

        geometry = self._normalize_geojson_geometry(payload.get("geometry"))
        if geometry is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="parcel geometry is required")
        source_srid = int(payload.get("geometrySourceSrid") or 4326)
        area_mu = self._measure_geojson_area_mu(db, geometry, source_srid)
        if area_mu is None or area_mu <= 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="parcel geometry is invalid")

        local_conflicts = self._find_local_geometry_conflicts(db, geometry, source_srid, payload.get("localParcels") or [])
        known_dkbms = [
            item.get("dkbm")
            for item in (payload.get("localParcels") or [])
            if isinstance(item, dict) and item.get("dkbm")
        ]
        db_conflicts = self._find_database_geometry_conflicts(
            db,
            batch.tenant_code,
            geometry,
            source_srid,
            exclude_dkbms=known_dkbms,
        )
        overlaps = local_conflicts + db_conflicts
        logger.info(
            "survey.validate_parcel_geometry result batch_id=%s contractor_uid=%s area_mu=%s local_conflicts=%s db_conflicts=%s valid=%s",
            batch_id,
            contractor_uid,
            area_mu,
            len(local_conflicts),
            len(db_conflicts),
            len(overlaps) == 0,
        )
        return {
            "valid": len(overlaps) == 0,
            "areaMu": area_mu,
            "overlaps": overlaps,
        }

    def generate_next_parcel_code(
        self,
        db: Session,
        batch_id: int,
        contractor_uid: str,
        current_user: User,
    ) -> dict:
        batch = self._ensure_batch(db, batch_id)
        if batch.status == "finished":
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid operation")
        result = self._get_result(db, batch_id, contractor_uid)
        if result.survey_status == "confirmed" or getattr(result, "is_locked", False):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid operation")
        data_access_service.ensure_code_in_scope(current_user, result.cbfbm, detail="out of scope")

        prefix = (result.group_region_code or result.cbfbm[:14] or batch.region_code or "")[:14]
        if not prefix:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="parcel code prefix is unavailable")

        existing_codes = db.scalars(
            select(SurveyDkResult.dkbm)
            .where(
                SurveyDkResult.tenant_code == batch.tenant_code,
                SurveyDkResult.dkbm.like(f"{prefix}%"),
            )
            .execution_options(skip_tenant_scope=True)
        ).all()

        max_sequence = 0
        for code in existing_codes:
            text = str(code or "").strip()
            if len(text) < len(prefix) + 5:
                continue
            suffix = text[len(prefix) : len(prefix) + 5]
            if suffix.isdigit():
                max_sequence = max(max_sequence, int(suffix))

        next_sequence = max_sequence + 1
        return {
            "prefix": prefix,
            "sequence": next_sequence,
            "dkbm": f"{prefix}{next_sequence:05d}",
        }

    def preview_split_parcel(
        self,
        db: Session,
        batch_id: int,
        contractor_uid: str,
        payload: dict,
        current_user: User,
    ) -> dict:
        batch = self._ensure_batch(db, batch_id)
        if batch.status == "finished":
            raise HTTPException(400, "invalid operation")
        result = self._get_result(db, batch_id, contractor_uid)
        if result.survey_status == "confirmed" or getattr(result, "is_locked", False):
            raise HTTPException(400, "invalid operation")
        data_access_service.ensure_code_in_scope(current_user, result.cbfbm, detail="out of scope")

        dkbm = payload["dkbm"]
        old_relation = db.scalars(
            select(SurveyCbdkxxResult).where(
                SurveyCbdkxxResult.dkbm == dkbm,
                SurveyCbdkxxResult.cbfbm == result.cbfbm,
                SurveyCbdkxxResult.result_status.notin_(("removed", "split_source")),
            )
        ).first()

        old_parcel = None
        pending_source_geometry = None
        if old_relation is not None:
            old_parcel = db.scalars(
                select(SurveyDkResult)
                .where(
                    SurveyDkResult.dkbm == old_relation.dkbm,
                    SurveyDkResult.result_status.notin_(("removed", "split_source")),
                )
                .order_by(SurveyDkResult.id.desc())
            ).first()
            if old_parcel is None:
                raise HTTPException(404, "parcel not found")
        else:
            # Parcel not in DB yet - may be a pending (unsaved) add_parcel.
            # The frontend must provide the source geometry in this case.
            src_geom = self._normalize_geojson_geometry(payload.get("sourceGeometry"))
            if src_geom is None:
                raise HTTPException(404, "parcel relation not found")
            pending_source_geometry = src_geom

        split_mode = str(payload.get("splitMode") or "area").strip().lower()
        if pending_source_geometry is not None:
            # Split a geometry that only exists in the frontend (not yet in DB).
            src_srid = int(payload.get("sourceGeometrySrid") or 4326)
            if split_mode == "geometry":
                split_result = self._split_geojson_by_shape(
                    db,
                    pending_source_geometry,
                    src_srid,
                    payload.get("splitGeometry"),
                    int(payload.get("geometrySourceSrid") or 4326),
                )
            else:
                # newScmj 口径为 ㎡（2026-11-04 统一），切割算法内部用亩，先换算。
                new_scmj = float(payload.get("newScmj") or 0)
                if new_scmj <= 0:
                    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="split area is required")
                split_result = self._split_geojson_by_direction(
                    db,
                    pending_source_geometry,
                    src_srid,
                    payload.get("splitDirection"),
                    new_scmj / SQM_PER_MU,
                    edge_index=self._parse_edge_index(payload.get("edgeIndex")),
                )
            # Build a minimal parcel-like object for _prepare_split_generated_parcels.
            class _PendingParcel:
                pass
            mock_parcel = _PendingParcel()
            mock_parcel.dkmc = payload.get("newDkmc") or dkbm
        else:
            if split_mode == "geometry":
                split_result = self._split_row_geometry_by_shape(
                    db,
                    old_parcel.id,
                    payload.get("splitGeometry"),
                    int(payload.get("geometrySourceSrid") or 4326),
                )
            else:
                # newScmj 口径为 ㎡（2026-11-04 统一），切割算法内部用亩，先换算。
                new_scmj = float(payload.get("newScmj") or 0)
                if new_scmj <= 0:
                    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="split area is required")
                split_result = self._split_row_geometry_by_direction(
                    db,
                    old_parcel.id,
                    payload.get("splitDirection"),
                    new_scmj / SQM_PER_MU,
                    edge_index=self._parse_edge_index(payload.get("edgeIndex")),
                )
            mock_parcel = old_parcel

        generated_parcels = self._prepare_split_generated_parcels(
            db,
            batch_id,
            contractor_uid,
            result,
            mock_parcel,
            split_mode,
            payload,
            split_result["parts"],
            current_user,
        )
        return {
            "sourceDkbm": dkbm,
            "splitMode": split_mode,
            "generatedParcels": generated_parcels,
        }

    def _normalize_geojson_geometry(self, geometry: dict | None) -> dict | None:
        if geometry is None:
            return None
        candidate = geometry
        if isinstance(candidate, dict) and candidate.get("type") == "Feature":
            candidate = candidate.get("geometry")
        if not isinstance(candidate, dict):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid parcel geometry")
        geometry_type = str(candidate.get("type") or "")
        if geometry_type not in {"Polygon", "MultiPolygon"}:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="parcel geometry must be Polygon or MultiPolygon")
        if not candidate.get("coordinates"):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="parcel geometry is empty")
        return candidate

    def _geojson_to_target_sql(self, geojson_param: str = "geojson", srid_param: str = "source_srid") -> str:
        """录入链路：前端画图默认 4326（geometrySourceSrid 可传），统一投影转换到目标带入库。

        与导入链路（progress 的坐标系闸门：错带直接拒收）不同，这里是交互录入，
        源坐标系是参数化的，必须转换而不是拒绝。
        """
        return (
            "ST_Multi(ST_CollectionExtract(ST_MakeValid("
            f"ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(:{geojson_param}), :{srid_param}), {get_target_srid()})"
            "), 3))"
        )

    def _measure_geojson_area_mu(self, db: Session, geometry: dict, source_srid: int) -> float | None:
        stmt = text(
            f"""
            WITH input_geom AS (
                SELECT {self._geojson_to_target_sql()} AS geom
            )
            SELECT
                CASE
                    WHEN geom IS NULL OR ST_IsEmpty(geom) THEN NULL
                    ELSE ROUND(CAST(ST_Area(geom) / 666.6666667 AS numeric), 4)
                END AS area_mu
            FROM input_geom
            """
        )
        try:
            area_mu = db.scalar(
                stmt,
                {
                    "geojson": json.dumps(geometry, ensure_ascii=False),
                    "source_srid": int(source_srid or 4326),
                },
            )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid parcel geometry") from exc
        return float(area_mu) if area_mu is not None else None

    def _find_local_geometry_conflicts(self, db: Session, geometry: dict, source_srid: int, local_parcels: list[dict] | None) -> list[dict]:
        candidate_parcels = [
            {
                "dkbm": item.get("dkbm"),
                "dkmc": item.get("dkmc"),
                "cbfbm": item.get("cbfbm"),
                "cbfmc": item.get("cbfmc"),
                "geometry": self._normalize_geojson_geometry(item.get("geometry")),
            }
            for item in (local_parcels or [])
            if isinstance(item, dict) and item.get("resultStatus") != "removed" and item.get("geometry")
        ]
        if not candidate_parcels:
            return []
        stmt = text(
            f"""
            WITH input_geom AS (
                SELECT """
            + self._geojson_to_target_sql()
            + f""" AS geom
            ),
            local_parcels AS (
                SELECT
                    item->>'dkbm' AS dkbm,
                    item->>'dkmc' AS dkmc,
                    item->>'cbfbm' AS cbfbm,
                    item->>'cbfmc' AS cbfmc,
                    ST_Multi(
                        ST_CollectionExtract(
                            ST_MakeValid(
                                ST_Transform(
                                    ST_SetSRID(ST_GeomFromGeoJSON((item->'geometry')::text), 4326),
                                    {get_target_srid()}
                                )
                            ),
                            3
                        )
                    ) AS geom
                FROM jsonb_array_elements(CAST(:local_parcels_json AS jsonb)) AS item
            )
            SELECT
                'local' AS source,
                dkbm,
                dkmc,
                cbfbm,
                cbfmc,
                ROUND(CAST(overlap_sqm / 666.6666667 AS numeric), 4) AS overlap_area_mu
            FROM (
                SELECT
                    local_parcels.dkbm,
                    local_parcels.dkmc,
                    local_parcels.cbfbm,
                    local_parcels.cbfmc,
                    ST_Area(ST_Intersection(local_parcels.geom, input_geom.geom)) AS overlap_sqm
                FROM local_parcels
                CROSS JOIN input_geom
                WHERE input_geom.geom IS NOT NULL
                  AND local_parcels.geom IS NOT NULL
                  AND NOT ST_IsEmpty(local_parcels.geom)
                  AND ST_Intersects(local_parcels.geom, input_geom.geom)
                  AND NOT ST_Touches(local_parcels.geom, input_geom.geom)
            ) candidates
            WHERE overlap_sqm > :overlap_tolerance_sqm
            ORDER BY overlap_area_mu DESC NULLS LAST, dkbm
            LIMIT 20
            """
        )
        rows = db.execute(
            stmt,
            {
                "geojson": json.dumps(geometry, ensure_ascii=False),
                "source_srid": int(source_srid or 4326),
                "local_parcels_json": json.dumps(candidate_parcels, ensure_ascii=False),
                "overlap_tolerance_sqm": PARCEL_OVERLAP_TOLERANCE_SQM,
            },
        ).mappings().all()
        return [
            {
                "source": row["source"],
                "dkbm": row["dkbm"],
                "dkmc": row["dkmc"],
                "cbfbm": row["cbfbm"],
                "cbfmc": row["cbfmc"],
                "overlapAreaMu": float(row["overlap_area_mu"]) if row["overlap_area_mu"] is not None else None,
            }
            for row in rows
        ]

    def _find_database_geometry_conflicts(
        self,
        db: Session,
        tenant_code: str,
        geometry: dict,
        source_srid: int,
        exclude_dkbms: list[str] | None = None,
    ) -> list[dict]:
        # 冲突检测同样受系统授权区域约束。只按 tenant_code（县）过滤会让授权到
        # 镇/村时把范围外地块、承包方的名称与重叠面积一并返回给前端。
        # 2026-12-05 方案 B：多区域授权——任一授权码前缀命中即纳入。
        authorized_regions = data_access_service.get_system_region_codes()

        params = {
            "tenant_code": tenant_code,
            "geojson": json.dumps(geometry, ensure_ascii=False),
            "source_srid": int(source_srid or 4326),
            "overlap_tolerance_sqm": PARCEL_OVERLAP_TOLERANCE_SQM,
        }
        if authorized_regions:
            pattern_parts = []
            for index, code in enumerate(authorized_regions):
                key = f"scope_region_{index}"
                params[key] = f"{code}%"
                pattern_parts.append(f"region_code LIKE :{key}")
            scope_sql = " AND (" + " OR ".join(pattern_parts) + ")"
        else:
            scope_sql = " AND FALSE"
        exclude_codes = [str(code).strip() for code in (exclude_dkbms or []) if str(code).strip()]
        exclude_sql = ""
        if exclude_codes:
            placeholders = []
            for index, code in enumerate(exclude_codes):
                key = f"exclude_dkbm_{index}"
                params[key] = code
                placeholders.append(f":{key}")
            exclude_sql = f" AND dk.dkbm NOT IN ({', '.join(placeholders)})"
        stmt = text(
            f"""
            WITH input_geom AS (
                SELECT {self._geojson_to_target_sql()} AS geom
            ),
            current_dk AS (
                SELECT DISTINCT ON (dkbm)
                    dkbm,
                    dkmc,
                    geom
                FROM public.survey_dk_result
                WHERE tenant_code = :tenant_code
                  AND result_status NOT IN ('removed', 'split_source')
                  AND geom IS NOT NULL
                  {scope_sql}
                ORDER BY dkbm, id DESC
            ),
            current_relation AS (
                SELECT DISTINCT ON (dkbm)
                    dkbm,
                    cbfbm
                FROM public.survey_cbdkxx_result
                WHERE tenant_code = :tenant_code
                  AND result_status NOT IN ('removed', 'split_source')
                  {scope_sql}
                ORDER BY dkbm, id DESC
            ),
            current_contractor AS (
                SELECT DISTINCT ON (cbfbm)
                    cbfbm,
                    cbfmc
                FROM public.survey_cbf_result
                WHERE tenant_code = :tenant_code
                  {scope_sql}
                ORDER BY cbfbm, id DESC
            )
            SELECT
                'database' AS source,
                dkbm,
                dkmc,
                cbfbm,
                cbfmc,
                ROUND(CAST(overlap_sqm / 666.6666667 AS numeric), 4) AS overlap_area_mu
            FROM (
                SELECT
                    dk.dkbm,
                    dk.dkmc,
                    relation.cbfbm AS cbfbm,
                    contractor.cbfmc AS cbfmc,
                    ST_Area(ST_Intersection(dk.geom, input_geom.geom)) AS overlap_sqm
                FROM current_dk AS dk
                CROSS JOIN input_geom
                LEFT JOIN current_relation AS relation ON relation.dkbm = dk.dkbm
                LEFT JOIN current_contractor AS contractor ON contractor.cbfbm = relation.cbfbm
                WHERE input_geom.geom IS NOT NULL
                  AND dk.geom IS NOT NULL
                  AND NOT ST_IsEmpty(dk.geom)
                  AND ST_Intersects(dk.geom, input_geom.geom)
                  AND NOT ST_Touches(dk.geom, input_geom.geom)
                  {exclude_sql}
            ) candidates
            WHERE overlap_sqm > :overlap_tolerance_sqm
            ORDER BY overlap_area_mu DESC NULLS LAST, dkbm
            LIMIT 20
            """
        )
        rows = db.execute(stmt, params).mappings().all()
        return [
            {
                "source": row["source"],
                "dkbm": row["dkbm"],
                "dkmc": row["dkmc"],
                "cbfbm": row["cbfbm"],
                "cbfmc": row["cbfmc"],
                "overlapAreaMu": float(row["overlap_area_mu"]) if row["overlap_area_mu"] is not None else None,
            }
            for row in rows
        ]

    def _write_survey_dk_geometry(self, db: Session, table_name: str, row_id: int, geometry: dict, source_srid: int) -> None:
        stmt = text(
            f"""
            UPDATE {table_name}
            SET geom = {self._geojson_to_target_sql()}
            WHERE id = :row_id
            """
        )
        try:
            db.execute(
                stmt,
                {
                    "row_id": row_id,
                    "geojson": json.dumps(geometry, ensure_ascii=False),
                    "source_srid": int(source_srid or 4326),
                },
            )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="failed to save parcel geometry") from exc
        # 图幅编号自动生成：随图形写入重算（派生字段，2026-12-04）。
        if table_name == "survey_dk_result":
            from app.services.survey.image_number import refresh_parcel_image_numbers

            refresh_parcel_image_numbers(db, [row_id])

    def _normalize_split_geometry(self, geometry: dict | None) -> dict | None:
        if geometry is None:
            return None
        candidate = geometry
        if isinstance(candidate, dict) and candidate.get("type") == "Feature":
            candidate = candidate.get("geometry")
        if not isinstance(candidate, dict):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid split geometry")
        geometry_type = str(candidate.get("type") or "")
        if geometry_type not in {"LineString", "MultiLineString", "Polygon", "MultiPolygon"}:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="split geometry must be line or polygon",
            )
        if not candidate.get("coordinates"):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="split geometry is empty")
        return candidate

    @staticmethod

    @staticmethod
    def _parse_geojson_text(value: str | None) -> dict | None:
        if not value:
            return None
        try:
            return json.loads(value)
        except (TypeError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid split geometry result") from exc

    def _load_result_geometry_extent(self, db: Session, row_id: int) -> dict:
        row = db.execute(
            text(
                """
                SELECT
                    ST_XMin(geom) AS min_x,
                    ST_YMin(geom) AS min_y,
                    ST_XMax(geom) AS max_x,
                    ST_YMax(geom) AS max_y,
                    ST_Area(geom) AS area_sqm
                FROM survey_dk_result
                WHERE id = :row_id
                  AND geom IS NOT NULL
                  AND NOT ST_IsEmpty(geom)
                """
            ),
            {"row_id": row_id},
        ).mappings().first()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="selected parcel does not have geometry",
            )
        return {
            "minX": float(row["min_x"]),
            "minY": float(row["min_y"]),
            "maxX": float(row["max_x"]),
            "maxY": float(row["max_y"]),
            "areaSqm": float(row["area_sqm"]),
        }

    @staticmethod

    @staticmethod
    def _direction_clip_bounds(direction: str, threshold: float, extent: dict) -> dict:
        min_x = extent["minX"]
        min_y = extent["minY"]
        max_x = extent["maxX"]
        max_y = extent["maxY"]
        padding = 1.0
        if direction == "east":
            return {"left": threshold, "bottom": min_y - padding, "right": max_x + padding, "top": max_y + padding}
        if direction == "west":
            return {"left": min_x - padding, "bottom": min_y - padding, "right": threshold, "top": max_y + padding}
        if direction == "south":
            return {"left": min_x - padding, "bottom": min_y - padding, "right": max_x + padding, "top": threshold}
        if direction == "north":
            return {"left": min_x - padding, "bottom": threshold, "right": max_x + padding, "top": max_y + padding}
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid split direction")

    def _measure_directional_split_area_sqm(self, db: Session, row_id: int, bounds: dict) -> float:
        area_sqm = db.scalar(
            text(
                f"""
                WITH source AS (
                    SELECT ST_Multi(ST_CollectionExtract(ST_MakeValid(geom), 3)) AS geom
                    FROM survey_dk_result
                    WHERE id = :row_id
                ),
                clip AS (
                    SELECT ST_MakeEnvelope(:left, :bottom, :right, :top, {get_target_srid()}) AS geom
                )
                SELECT COALESCE(
                    ST_Area(
                        ST_Multi(
                            ST_CollectionExtract(
                                ST_MakeValid(ST_Intersection(source.geom, clip.geom)),
                                3
                            )
                        )
                    ),
                    0
                )
                FROM source
                CROSS JOIN clip
                """
            ),
            {"row_id": row_id, **bounds},
        )
        return float(area_sqm or 0)

    def _split_rows_to_parts(self, rows: list[dict] | None) -> list[dict]:
        parts: list[dict] = []
        for row in rows or []:
            geometry = self._parse_geojson_text(row.get("geojson"))
            area_mu = float(row["area_mu"]) if row.get("area_mu") is not None else 0
            if geometry and area_mu > 0:
                parts.append({
                    "geometry": geometry,
                    "areaMu": round(area_mu, 4),
                })
        return parts

    # ------------------------------------------------------------------
    # 按边平行切割（edge split）：用户选择源地块的一条外环边，切割线平行于
    # 该边，把与所选边相邻、面积等于目标值的部分切出去。实现方式：取边角度
    # θ，把几何旋转 -θ（边变水平），在旋转坐标系内对切割线偏距做二分逼近目
    # 标面积，切完再转回原坐标系输出。
    # ------------------------------------------------------------------

    _ROW_SOURCE_SQL = (
        "SELECT ST_Multi(ST_CollectionExtract(ST_MakeValid(geom), 3)) AS geom "
        "FROM survey_dk_result WHERE id = :row_id"
    )

    def _geojson_source_sql(self) -> str:
        return f"SELECT {self._geojson_to_target_sql('src_geojson', 'src_srid')} AS geom"

    @staticmethod
    def _parse_edge_index(value) -> int | None:
        if value is None or value == "":
            return None
        try:
            return int(value)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid edge index") from exc

    def _load_edge_frame(self, db: Session, source_sql: str, params: dict, edge_index: int) -> dict:
        """取最大多边形的外环与内部参考点，计算所选边的旋转基准（角度/枢轴/内侧方向）。"""
        row = db.execute(
            text(
                f"""
                WITH src AS ({source_sql}),
                polys AS (SELECT (ST_Dump(geom)).geom AS p FROM src),
                biggest AS (SELECT p FROM polys ORDER BY ST_Area(p) DESC LIMIT 1)
                SELECT
                    ST_AsGeoJSON(ST_ExteriorRing(p)) AS ring_geojson,
                    ST_X(ST_PointOnSurface(p)) AS pos_x,
                    ST_Y(ST_PointOnSurface(p)) AS pos_y
                FROM biggest
                """
            ),
            dict(params),
        ).mappings().first()
        if row is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="parcel geometry is empty")
        try:
            ring = json.loads(row["ring_geojson"])["coordinates"]
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="parcel geometry ring is invalid") from exc
        return self._compute_edge_frame(ring, (float(row["pos_x"]), float(row["pos_y"])), int(edge_index))

    @staticmethod
    def _compute_edge_frame(ring, interior_point, edge_index: int) -> dict:
        points = list(ring)
        if len(points) > 1 and points[0] == points[-1]:
            points = points[:-1]
        count = len(points)
        if count < 3:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="parcel ring is invalid")
        if edge_index < 0 or edge_index >= count:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"edge index out of range 0-{count - 1}",
            )
        ax, ay = float(points[edge_index][0]), float(points[edge_index][1])
        bx, by = float(points[(edge_index + 1) % count][0]), float(points[(edge_index + 1) % count][1])
        theta = math.atan2(by - ay, bx - ax)
        px, py = ax, ay
        ix, iy = interior_point
        dx, dy = ix - px, iy - py
        cos_r, sin_r = math.cos(-theta), math.sin(-theta)
        rotated_iy = py + dx * sin_r + dy * cos_r
        side = 1 if rotated_iy > py else (-1 if rotated_iy < py else 0)
        if side == 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="cannot determine edge side")
        return {"theta": theta, "px": px, "py": py, "side": side, "edgeIndex": edge_index, "ringSize": count}

    def _load_rotated_extent(self, db: Session, source_sql: str, params: dict, rot_params: dict) -> dict:
        row = db.execute(
            text(
                f"""
                WITH src AS ({source_sql}),
                rot AS (SELECT ST_Rotate(src.geom, :rot, :px, :py) AS geom FROM src)
                SELECT
                    ST_XMin(geom) AS min_x,
                    ST_YMin(geom) AS min_y,
                    ST_XMax(geom) AS max_x,
                    ST_YMax(geom) AS max_y,
                    ST_Area(geom) AS area_sqm
                FROM rot
                """
            ),
            {**params, **rot_params},
        ).mappings().first()
        if row is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="parcel geometry is empty")
        return {
            "minX": float(row["min_x"]),
            "minY": float(row["min_y"]),
            "maxX": float(row["max_x"]),
            "maxY": float(row["max_y"]),
            "areaSqm": float(row["area_sqm"]),
        }

    def _measure_rotated_clip_area_sqm(
        self, db: Session, source_sql: str, params: dict, rot_params: dict, bounds: dict
    ) -> float:
        area_sqm = db.scalar(
            text(
                f"""
                WITH src AS ({source_sql}),
                rot AS (SELECT ST_Rotate(src.geom, :rot, :px, :py) AS geom FROM src),
                clip AS (
                    SELECT ST_MakeEnvelope(:left, :bottom, :right, :top, {get_target_srid()}) AS geom
                )
                SELECT COALESCE(
                    ST_Area(
                        ST_Multi(
                            ST_CollectionExtract(
                                ST_MakeValid(ST_Intersection(rot.geom, clip.geom)),
                                3
                            )
                        )
                    ),
                    0
                )
                FROM rot
                CROSS JOIN clip
                """
            ),
            {**params, **rot_params, **bounds},
        )
        return float(area_sqm or 0)

    def _split_rotated_fragments(
        self, db: Session, source_sql: str, params: dict, rot_params: dict, bounds: dict
    ) -> list[dict]:
        rows = db.execute(
            text(
                f"""
                WITH src AS ({source_sql}),
                rot AS (SELECT ST_Rotate(src.geom, :rot, :px, :py) AS geom FROM src),
                clip AS (
                    SELECT ST_MakeEnvelope(:left, :bottom, :right, :top, {get_target_srid()}) AS geom
                ),
                fragments AS (
                    SELECT
                        0 AS part_group,
                        ST_Multi(ST_CollectionExtract(ST_MakeValid((dump).geom), 3)) AS geom
                    FROM rot
                    CROSS JOIN clip
                    CROSS JOIN LATERAL ST_Dump(
                        ST_CollectionExtract(ST_MakeValid(ST_Intersection(rot.geom, clip.geom)), 3)
                    ) AS dump
                    UNION ALL
                    SELECT
                        1 AS part_group,
                        ST_Multi(ST_CollectionExtract(ST_MakeValid((dump).geom), 3)) AS geom
                    FROM rot
                    CROSS JOIN clip
                    CROSS JOIN LATERAL ST_Dump(
                        ST_CollectionExtract(ST_MakeValid(ST_Difference(rot.geom, clip.geom)), 3)
                    ) AS dump
                )
                SELECT
                    part_group,
                    ST_AsGeoJSON(ST_Transform(ST_Rotate(geom, :rot_back, :px, :py), 4326)) AS geojson,
                    ROUND(CAST(ST_Area(geom) / 666.6666667 AS numeric), 4) AS area_mu
                FROM fragments
                WHERE geom IS NOT NULL
                  AND NOT ST_IsEmpty(geom)
                ORDER BY part_group, ST_Area(geom) DESC, ST_XMin(geom), ST_YMin(geom)
                """
            ),
            {**params, **rot_params, "rot_back": -rot_params["rot"], **bounds},
        ).mappings().all()
        return self._split_rows_to_parts(rows)

    def _split_geometry_by_edge(
        self, db: Session, source_sql: str, params: dict, edge_index: int, target_area_mu: float
    ) -> dict:
        frame = self._load_edge_frame(db, source_sql, params, edge_index)
        rot_params = {"rot": -frame["theta"], "px": frame["px"], "py": frame["py"]}
        extent = self._load_rotated_extent(db, source_sql, params, rot_params)
        target_area_sqm = float(target_area_mu) * 666.6666667
        source_area_sqm = float(extent["areaSqm"])
        if target_area_sqm <= 0 or target_area_sqm >= source_area_sqm:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="split area must be smaller than source parcel area",
            )
        if frame["side"] > 0:
            span = extent["maxY"] - frame["py"]
        else:
            span = frame["py"] - extent["minY"]
        if span <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="failed to split parcel along selected edge",
            )

        padding = 1.0

        def strip_bounds(distance: float) -> dict:
            if frame["side"] > 0:
                return {
                    "left": extent["minX"] - padding,
                    "bottom": frame["py"],
                    "right": extent["maxX"] + padding,
                    "top": frame["py"] + distance,
                }
            return {
                "left": extent["minX"] - padding,
                "bottom": frame["py"] - distance,
                "right": extent["maxX"] + padding,
                "top": frame["py"],
            }

        low, high = 0.0, span + padding
        for _ in range(40):
            middle = (low + high) / 2
            area_sqm = self._measure_rotated_clip_area_sqm(
                db, source_sql, params, rot_params, strip_bounds(middle)
            )
            if area_sqm < target_area_sqm:
                low = middle
            else:
                high = middle
        bounds = strip_bounds((low + high) / 2)
        parts = self._split_rotated_fragments(db, source_sql, params, rot_params, bounds)
        if len(parts) < 2:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="failed to split parcel along selected edge",
            )
        return {"parts": parts}

    def _split_row_geometry_by_direction(
        self,
        db: Session,
        row_id: int,
        direction: str,
        target_area_mu: float,
        edge_index: int | None = None,
    ) -> dict:
        if edge_index is not None:
            return self._split_geometry_by_edge(
                db, self._ROW_SOURCE_SQL, {"row_id": row_id}, int(edge_index), target_area_mu
            )
        normalized_direction = str(direction or "").strip().lower()
        if normalized_direction not in {"east", "west", "south", "north"}:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid split direction")
        extent = self._load_result_geometry_extent(db, row_id)
        target_area_sqm = float(target_area_mu) * 666.6666667
        source_area_sqm = float(extent["areaSqm"])
        if target_area_sqm <= 0 or target_area_sqm >= source_area_sqm:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="split area must be smaller than source parcel area")

        low = extent["minX"] if normalized_direction in {"east", "west"} else extent["minY"]
        high = extent["maxX"] if normalized_direction in {"east", "west"} else extent["maxY"]
        increasing = normalized_direction in {"west", "south"}
        for _ in range(32):
            middle = (low + high) / 2
            bounds = self._direction_clip_bounds(normalized_direction, middle, extent)
            current_area_sqm = self._measure_directional_split_area_sqm(db, row_id, bounds)
            if increasing:
                if current_area_sqm < target_area_sqm:
                    low = middle
                else:
                    high = middle
            else:
                if current_area_sqm > target_area_sqm:
                    low = middle
                else:
                    high = middle
        threshold = (low + high) / 2
        bounds = self._direction_clip_bounds(normalized_direction, threshold, extent)
        rows = db.execute(
            text(
                f"""
                WITH source AS (
                    SELECT ST_Multi(ST_CollectionExtract(ST_MakeValid(geom), 3)) AS geom
                    FROM survey_dk_result
                    WHERE id = :row_id
                ),
                clip AS (
                    SELECT ST_MakeEnvelope(:left, :bottom, :right, :top, {get_target_srid()}) AS geom
                ),
                fragments AS (
                    SELECT
                        0 AS part_group,
                        ST_Multi(ST_CollectionExtract(ST_MakeValid((dump).geom), 3)) AS geom
                    FROM source
                    CROSS JOIN clip
                    CROSS JOIN LATERAL ST_Dump(
                        ST_CollectionExtract(ST_MakeValid(ST_Intersection(source.geom, clip.geom)), 3)
                    ) AS dump
                    UNION ALL
                    SELECT
                        1 AS part_group,
                        ST_Multi(ST_CollectionExtract(ST_MakeValid((dump).geom), 3)) AS geom
                    FROM source
                    CROSS JOIN clip
                    CROSS JOIN LATERAL ST_Dump(
                        ST_CollectionExtract(ST_MakeValid(ST_Difference(source.geom, clip.geom)), 3)
                    ) AS dump
                )
                SELECT
                    part_group,
                    ST_AsGeoJSON(ST_Transform(geom, 4326)) AS geojson,
                    ROUND(CAST(ST_Area(geom) / 666.6666667 AS numeric), 4) AS area_mu
                FROM fragments
                WHERE geom IS NOT NULL
                  AND NOT ST_IsEmpty(geom)
                ORDER BY part_group, ST_Area(geom) DESC, ST_XMin(geom), ST_YMin(geom)
                """
            ),
            {"row_id": row_id, **bounds},
        ).mappings().all()
        parts = self._split_rows_to_parts(rows)
        if len(parts) < 2:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="failed to split parcel by direction")
        return {"parts": parts}

    def _split_row_geometry_by_shape(
        self,
        db: Session,
        row_id: int,
        split_geometry: dict,
        source_srid: int,
    ) -> dict:
        normalized_geometry = self._normalize_split_geometry(split_geometry)
        if normalized_geometry is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="split geometry is required")
        geometry_type = str(normalized_geometry.get("type") or "")
        params = {
            "row_id": row_id,
            "geojson": json.dumps(normalized_geometry, ensure_ascii=False),
            "source_srid": int(source_srid or 4326),
        }
        if geometry_type in {"Polygon", "MultiPolygon"}:
            stmt = text(
                f"""
                WITH source AS (
                    SELECT ST_Multi(ST_CollectionExtract(ST_MakeValid(geom), 3)) AS geom
                    FROM survey_dk_result
                    WHERE id = :row_id
                ),
                splitter AS (
                    SELECT ST_MakeValid({self._geojson_to_target_sql()}) AS geom
                ),
                fragments AS (
                    SELECT
                        0 AS part_group,
                        ST_Multi(ST_CollectionExtract(ST_MakeValid((dump).geom), 3)) AS geom
                    FROM source
                    CROSS JOIN splitter
                    CROSS JOIN LATERAL ST_Dump(
                        ST_CollectionExtract(ST_MakeValid(ST_Intersection(source.geom, splitter.geom)), 3)
                    ) AS dump
                    UNION ALL
                    SELECT
                        1 AS part_group,
                        ST_Multi(ST_CollectionExtract(ST_MakeValid((dump).geom), 3)) AS geom
                    FROM source
                    CROSS JOIN splitter
                    CROSS JOIN LATERAL ST_Dump(
                        ST_CollectionExtract(ST_MakeValid(ST_Difference(source.geom, splitter.geom)), 3)
                    ) AS dump
                )
                SELECT
                    part_group,
                    ST_AsGeoJSON(ST_Transform(geom, 4326)) AS geojson,
                    ROUND(CAST(ST_Area(geom) / 666.6666667 AS numeric), 4) AS area_mu
                FROM fragments
                WHERE geom IS NOT NULL
                  AND NOT ST_IsEmpty(geom)
                ORDER BY part_group, ST_Area(geom) DESC, ST_XMin(geom), ST_YMin(geom)
                """
            )
        else:
            stmt = text(
                f"""
                WITH source AS (
                    SELECT ST_Multi(ST_CollectionExtract(ST_MakeValid(geom), 3)) AS geom
                    FROM survey_dk_result
                    WHERE id = :row_id
                ),
                splitter AS (
                    SELECT ST_MakeValid(
                        ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(:geojson), :source_srid), {get_target_srid()})
                    ) AS geom
                ),
                fragments AS (
                    SELECT
                        0 AS part_group,
                        ST_Multi(ST_CollectionExtract(ST_MakeValid((dump).geom), 3)) AS geom
                    FROM source
                    CROSS JOIN splitter
                    CROSS JOIN LATERAL ST_Dump(ST_Split(source.geom, splitter.geom)) AS dump
                )
                SELECT
                    part_group,
                    ST_AsGeoJSON(ST_Transform(geom, 4326)) AS geojson,
                    ROUND(CAST(ST_Area(geom) / 666.6666667 AS numeric), 4) AS area_mu
                FROM fragments
                WHERE geom IS NOT NULL
                  AND NOT ST_IsEmpty(geom)
                ORDER BY ST_Area(geom) DESC, ST_XMin(geom), ST_YMin(geom)
                """
            )
        rows = db.execute(stmt, params).mappings().all()
        parts = self._split_rows_to_parts(rows)
        if geometry_type in {"LineString", "MultiLineString"} and len(parts) < 2:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="split line does not divide the parcel")
        if len(parts) < 2:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="split geometry is invalid")
        return {"parts": parts}

    def _load_geojson_geometry_extent(self, db: Session, geometry: dict, source_srid: int) -> dict:
        row = db.execute(
            text(
                f"""
                WITH src AS (
                    SELECT {self._geojson_to_target_sql('src_geojson', 'src_srid')} AS geom
                )
                SELECT
                    ST_XMin(geom) AS min_x,
                    ST_YMin(geom) AS min_y,
                    ST_XMax(geom) AS max_x,
                    ST_YMax(geom) AS max_y,
                    ST_Area(geom) AS area_sqm
                FROM src
                WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
                """
            ),
            {"src_geojson": json.dumps(geometry, ensure_ascii=False), "src_srid": int(source_srid or 4326)},
        ).mappings().first()
        if row is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="source geometry is invalid")
        return {
            "minX": float(row["min_x"]),
            "minY": float(row["min_y"]),
            "maxX": float(row["max_x"]),
            "maxY": float(row["max_y"]),
            "areaSqm": float(row["area_sqm"]),
        }

    def _measure_geojson_clip_area_sqm(self, db: Session, geometry: dict, source_srid: int, bounds: dict) -> float:
        area_sqm = db.scalar(
            text(
                f"""
                WITH source AS (
                    SELECT {self._geojson_to_target_sql('src_geojson', 'src_srid')} AS geom
                ),
                clip AS (
                    SELECT ST_MakeEnvelope(:left, :bottom, :right, :top, {get_target_srid()}) AS geom
                )
                SELECT COALESCE(
                    ST_Area(
                        ST_Multi(
                            ST_CollectionExtract(
                                ST_MakeValid(ST_Intersection(source.geom, clip.geom)),
                                3
                            )
                        )
                    ),
                    0
                )
                FROM source
                CROSS JOIN clip
                """
            ),
            {"src_geojson": json.dumps(geometry, ensure_ascii=False), "src_srid": int(source_srid or 4326), **bounds},
        )
        return float(area_sqm or 0)

    def _split_geojson_by_shape(
        self,
        db: Session,
        source_geometry: dict,
        source_srid: int,
        split_geometry: dict,
        split_srid: int,
    ) -> dict:
        normalized_geometry = self._normalize_split_geometry(split_geometry)
        if normalized_geometry is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="split geometry is required")
        geometry_type = str(normalized_geometry.get("type") or "")
        params = {
            "src_geojson": json.dumps(source_geometry, ensure_ascii=False),
            "src_srid": int(source_srid or 4326),
            "geojson": json.dumps(normalized_geometry, ensure_ascii=False),
            "source_srid": int(split_srid or 4326),
        }
        if geometry_type in {"Polygon", "MultiPolygon"}:
            stmt = text(
                f"""
                WITH source AS (
                    SELECT {self._geojson_to_target_sql('src_geojson', 'src_srid')} AS geom
                ),
                splitter AS (
                    SELECT ST_MakeValid({self._geojson_to_target_sql()}) AS geom
                ),
                fragments AS (
                    SELECT
                        0 AS part_group,
                        ST_Multi(ST_CollectionExtract(ST_MakeValid((dump).geom), 3)) AS geom
                    FROM source
                    CROSS JOIN splitter
                    CROSS JOIN LATERAL ST_Dump(
                        ST_CollectionExtract(ST_MakeValid(ST_Intersection(source.geom, splitter.geom)), 3)
                    ) AS dump
                    UNION ALL
                    SELECT
                        1 AS part_group,
                        ST_Multi(ST_CollectionExtract(ST_MakeValid((dump).geom), 3)) AS geom
                    FROM source
                    CROSS JOIN splitter
                    CROSS JOIN LATERAL ST_Dump(
                        ST_CollectionExtract(ST_MakeValid(ST_Difference(source.geom, splitter.geom)), 3)
                    ) AS dump
                )
                SELECT
                    part_group,
                    ST_AsGeoJSON(ST_Transform(geom, 4326)) AS geojson,
                    ROUND(CAST(ST_Area(geom) / 666.6666667 AS numeric), 4) AS area_mu
                FROM fragments
                WHERE geom IS NOT NULL
                  AND NOT ST_IsEmpty(geom)
                ORDER BY part_group, ST_Area(geom) DESC, ST_XMin(geom), ST_YMin(geom)
                """
            )
        else:
            stmt = text(
                f"""
                WITH source AS (
                    SELECT {self._geojson_to_target_sql('src_geojson', 'src_srid')} AS geom
                ),
                splitter AS (
                    SELECT ST_MakeValid(
                        ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(:geojson), :source_srid), {get_target_srid()})
                    ) AS geom
                ),
                fragments AS (
                    SELECT
                        0 AS part_group,
                        ST_Multi(ST_CollectionExtract(ST_MakeValid((dump).geom), 3)) AS geom
                    FROM source
                    CROSS JOIN splitter
                    CROSS JOIN LATERAL ST_Dump(ST_Split(source.geom, splitter.geom)) AS dump
                )
                SELECT
                    part_group,
                    ST_AsGeoJSON(ST_Transform(geom, 4326)) AS geojson,
                    ROUND(CAST(ST_Area(geom) / 666.6666667 AS numeric), 4) AS area_mu
                FROM fragments
                WHERE geom IS NOT NULL
                  AND NOT ST_IsEmpty(geom)
                ORDER BY ST_Area(geom) DESC, ST_XMin(geom), ST_YMin(geom)
                """
            )
        rows = db.execute(stmt, params).mappings().all()
        parts = self._split_rows_to_parts(rows)
        if geometry_type in {"LineString", "MultiLineString"} and len(parts) < 2:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="split line does not divide the parcel")
        if len(parts) < 2:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="split geometry is invalid")
        return {"parts": parts}

    def _split_geojson_by_direction(
        self,
        db: Session,
        source_geometry: dict,
        source_srid: int,
        direction: str,
        target_area_mu: float,
        edge_index: int | None = None,
    ) -> dict:
        if edge_index is not None:
            return self._split_geometry_by_edge(
                db,
                self._geojson_source_sql(),
                {
                    "src_geojson": json.dumps(source_geometry, ensure_ascii=False),
                    "src_srid": int(source_srid or 4326),
                },
                int(edge_index),
                target_area_mu,
            )
        normalized_direction = str(direction or "").strip().lower()
        if normalized_direction not in {"east", "west", "south", "north"}:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid split direction")
        extent = self._load_geojson_geometry_extent(db, source_geometry, source_srid)
        target_area_sqm = float(target_area_mu) * 666.6666667
        source_area_sqm = float(extent["areaSqm"])
        if target_area_sqm <= 0 or target_area_sqm >= source_area_sqm:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="split area must be smaller than source parcel area")

        low = extent["minX"] if normalized_direction in {"east", "west"} else extent["minY"]
        high = extent["maxX"] if normalized_direction in {"east", "west"} else extent["maxY"]
        increasing = normalized_direction in {"west", "south"}
        for _ in range(32):
            middle = (low + high) / 2
            bounds = self._direction_clip_bounds(normalized_direction, middle, extent)
            current_area_sqm = self._measure_geojson_clip_area_sqm(db, source_geometry, source_srid, bounds)
            if increasing:
                if current_area_sqm < target_area_sqm:
                    low = middle
                else:
                    high = middle
            else:
                if current_area_sqm > target_area_sqm:
                    low = middle
                else:
                    high = middle
        threshold = (low + high) / 2
        bounds = self._direction_clip_bounds(normalized_direction, threshold, extent)
        rows = db.execute(
            text(
                f"""
                WITH source AS (
                    SELECT {self._geojson_to_target_sql('src_geojson', 'src_srid')} AS geom
                ),
                clip AS (
                    SELECT ST_MakeEnvelope(:left, :bottom, :right, :top, {get_target_srid()}) AS geom
                ),
                fragments AS (
                    SELECT
                        0 AS part_group,
                        ST_Multi(ST_CollectionExtract(ST_MakeValid((dump).geom), 3)) AS geom
                    FROM source
                    CROSS JOIN clip
                    CROSS JOIN LATERAL ST_Dump(
                        ST_CollectionExtract(ST_MakeValid(ST_Intersection(source.geom, clip.geom)), 3)
                    ) AS dump
                    UNION ALL
                    SELECT
                        1 AS part_group,
                        ST_Multi(ST_CollectionExtract(ST_MakeValid((dump).geom), 3)) AS geom
                    FROM source
                    CROSS JOIN clip
                    CROSS JOIN LATERAL ST_Dump(
                        ST_CollectionExtract(ST_MakeValid(ST_Difference(source.geom, clip.geom)), 3)
                    ) AS dump
                )
                SELECT
                    part_group,
                    ST_AsGeoJSON(ST_Transform(geom, 4326)) AS geojson,
                    ROUND(CAST(ST_Area(geom) / 666.6666667 AS numeric), 4) AS area_mu
                FROM fragments
                WHERE geom IS NOT NULL
                  AND NOT ST_IsEmpty(geom)
                ORDER BY part_group, ST_Area(geom) DESC, ST_XMin(geom), ST_YMin(geom)
                """
            ),
            {"src_geojson": json.dumps(source_geometry, ensure_ascii=False), "src_srid": int(source_srid or 4326), **bounds},
        ).mappings().all()
        parts = self._split_rows_to_parts(rows)
        if len(parts) < 2:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="failed to split parcel by direction")
        return {"parts": parts}

    # ------------------------------------------------------------------
    # 批量分割（大地块 → 多户）：沿一个方向基准（外环某条边或绘制的方向线）
    # 连续平行切 N 刀，逐刀按「累计目标面积」定位，末刀之后的剩余部分整体
    # 作为最后一块输出 —— 保证 Σ子块面积 = 大地块面积（分块严丝合缝）。
    # 实现复用按边切割的旋转框思路：把几何旋转到"基准线水平"的坐标系，
    # 在旋转系内对每条切割线的偏距做二分逼近（条带面积单调递增）。
    # ------------------------------------------------------------------

    def validate_big_parcel_geometry(self, db: Session, geometry: dict, source_srid: int) -> float:
        """大地块口径校验：必须是单个简单 Polygon（MultiPolygon / 自相交直接拒绝）。

        返回目标坐标系下的实测面积（㎡），供面积勾稽复用。
        """
        normalized = self._normalize_geojson_geometry(geometry)
        if normalized.get("type") != "Polygon":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="大地块必须是单个 Polygon（不支持 MultiPolygon）",
            )
        row = db.execute(
            text(
                f"""
                WITH src AS (
                    SELECT ST_Transform(
                        ST_SetSRID(ST_GeomFromGeoJSON(:src_geojson), :src_srid), {get_target_srid()}
                    ) AS raw
                ),
                fixed AS (
                    SELECT ST_Multi(ST_CollectionExtract(ST_MakeValid(raw), 3)) AS geom FROM src
                )
                SELECT
                    ST_IsValid(raw) AND ST_IsSimple(raw) AS is_simple,
                    ST_Area(geom) AS area_sqm
                FROM src CROSS JOIN fixed
                """
            ),
            {
                "src_geojson": json.dumps(geometry, ensure_ascii=False),
                "src_srid": int(source_srid or 4326),
            },
        ).mappings().first()
        if row is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="大地块图形无效")
        if not row["is_simple"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="大地块图形存在自相交或无效环，请修改为简单多边形后重试",
            )
        area_sqm = float(row["area_sqm"] or 0)
        if area_sqm <= 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="大地块图形无效（面积为 0）")
        return area_sqm

    @staticmethod
    def _frame_from_segment(ax: float, ay: float, bx: float, by: float, interior_point) -> dict:
        """由基准线段 (ax,ay)→(bx,by) 与内部参考点计算旋转框架。

        theta = 基准线方向角；px/py = 基准线起点（旋转枢轴）；
        side = 内部参考点在旋转系中相对基准线的方位（+1/-1）。
        """
        theta = math.atan2(by - ay, bx - ax)
        px, py = ax, ay
        ix, iy = interior_point
        dx, dy = ix - px, iy - py
        cos_r, sin_r = math.cos(-theta), math.sin(-theta)
        rotated_iy = py + dx * sin_r + dy * cos_r
        side = 1 if rotated_iy > py else (-1 if rotated_iy < py else 0)
        if side == 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="cannot determine edge side")
        return {"theta": theta, "px": px, "py": py, "side": side}

    def _load_direction_frame(self, db: Session, source_sql: str, params: dict, direction: dict) -> dict:
        """解析批量分割的方向基准：{"type":"edge","edgeIndex":k} 或 {"type":"line","coordinates":[[x,y],...]}。

        边基准直接复用按边切割的框架；线基准取方向线第一段的方向角与起点
        （坐标统一换到目标坐标系），内部参考点取最大多边形内部一点。
        """
        if not isinstance(direction, dict):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="split direction is required")
        direction_type = str(direction.get("type") or "").strip().lower()
        if direction_type == "edge":
            edge_index = self._parse_edge_index(direction.get("edgeIndex"))
            return self._load_edge_frame(db, source_sql, params, edge_index)
        if direction_type != "line":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail='split direction type must be "edge" or "line"',
            )
        coords = direction.get("coordinates")
        if not isinstance(coords, list) or len(coords) < 2:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="方向线至少需要两个坐标点",
            )
        dir_geojson = json.dumps({"type": "LineString", "coordinates": coords}, ensure_ascii=False)
        row = db.execute(
            text(
                f"""
                WITH src AS ({source_sql}),
                polys AS (SELECT (ST_Dump(geom)).geom AS p FROM src),
                biggest AS (SELECT p FROM polys ORDER BY ST_Area(p) DESC LIMIT 1),
                line AS (
                    SELECT ST_MakeValid(
                        ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(:dir_geojson), :dir_srid), {get_target_srid()})
                    ) AS geom
                ),
                segments AS (
                    SELECT ST_LineMerge(line.geom) AS merged FROM line
                )
                SELECT
                    ST_X(ST_PointN(merged, 1)) AS a_x,
                    ST_Y(ST_PointN(merged, 1)) AS a_y,
                    ST_X(ST_PointN(merged, 2)) AS b_x,
                    ST_Y(ST_PointN(merged, 2)) AS b_y,
                    ST_X(ST_PointOnSurface(biggest.p)) AS pos_x,
                    ST_Y(ST_PointOnSurface(biggest.p)) AS pos_y
                FROM segments CROSS JOIN biggest
                """
            ),
            {
                **params,
                "dir_geojson": dir_geojson,
                "dir_srid": int(direction.get("srid") or 4326),
            },
        ).mappings().first()
        if row is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="方向线无效或大地块图形为空")
        frame = self._frame_from_segment(
            float(row["a_x"]), float(row["a_y"]),
            float(row["b_x"]), float(row["b_y"]),
            (float(row["pos_x"]), float(row["pos_y"])),
        )
        return frame

    def _split_geojson_multi_by_direction(
        self,
        db: Session,
        source_geometry: dict,
        source_srid: int,
        direction: dict,
        target_areas_sqm: list[float],
    ) -> dict:
        """沿方向基准连续切 len(target_areas_sqm)+1 块。

        target_areas_sqm 是前 N-1 块的目标面积（㎡），最后一块承接剩余面积。
        返回 {"sourceAreaSqm", "parts": [{"geometry"(4326 GeoJSON), "areaSqm", "areaMu"}]}，
        parts 顺序 = 切割顺序（沿基准线由近及远），与农户列表顺序一一对应。
        """
        source_area_sqm = self.validate_big_parcel_geometry(db, source_geometry, source_srid)
        targets = [float(value) for value in (target_areas_sqm or [])]
        if any(value <= 0 for value in targets):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="每户分配面积必须大于 0")
        if targets and sum(targets) >= source_area_sqm:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="分配总面积不能大于等于大地块实测面积",
            )

        source_sql = self._geojson_source_sql()
        params = {
            "src_geojson": json.dumps(source_geometry, ensure_ascii=False),
            "src_srid": int(source_srid or 4326),
        }
        frame = self._load_direction_frame(db, source_sql, params, direction)
        rot_params = {"rot": -frame["theta"], "px": frame["px"], "py": frame["py"]}
        extent = self._load_rotated_extent(db, source_sql, params, rot_params)
        side = int(frame["side"])
        py = float(frame["py"])
        span = (float(extent["maxY"]) - py) if side > 0 else (py - float(extent["minY"]))
        if span <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="failed to split parcel along the given direction",
            )
        padding = 1.0

        def strip_bounds(d0: float, d1: float) -> dict:
            if side > 0:
                return {
                    "left": extent["minX"] - padding,
                    "bottom": py + d0,
                    "right": extent["maxX"] + padding,
                    "top": py + d1,
                }
            return {
                "left": extent["minX"] - padding,
                "bottom": py - d1,
                "right": extent["maxX"] + padding,
                "top": py - d0,
            }

        # 逐刀二分：第 k 刀位置满足「从基准线到第 k 刀的累计面积 = 前 k 块目标面积之和」。
        cut_distances: list[float] = []
        low_d = 0.0
        cumulative = 0.0
        for target in targets:
            cumulative += target
            lo, hi = low_d, span + padding
            for _ in range(40):
                middle = (lo + hi) / 2
                area_sqm = self._measure_rotated_clip_area_sqm(
                    db, source_sql, params, rot_params, strip_bounds(0.0, middle)
                )
                if area_sqm < cumulative:
                    lo = middle
                else:
                    hi = middle
            cut_distance = (lo + hi) / 2
            cut_distances.append(cut_distance)
            low_d = cut_distance

        # 按刀位提取各块：前 N-1 块 = 相邻两刀之间的条带，末块 = 减去全部条带后的剩余。
        # 无刀位（单户整块）时用一个覆盖全域的条带输出单块。
        strips: list[dict] = []
        previous = 0.0
        for distance in cut_distances:
            strips.append(strip_bounds(previous, distance))
            previous = distance
        if not strips:
            strips.append(strip_bounds(0.0, span + padding))
            previous = span + padding
        parts = self._extract_rotated_strips(
            db, source_sql, params, rot_params, strips, strip_bounds(previous, span + padding)
        )
        if len(parts) != len(targets) + 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="failed to split parcel by direction",
            )
        return {"sourceAreaSqm": source_area_sqm, "parts": parts}

    def _extract_rotated_strips(
        self,
        db: Session,
        source_sql: str,
        params: dict,
        rot_params: dict,
        strips: list[dict],
        rest_bounds: dict,
    ) -> list[dict]:
        """在旋转坐标系内按条带包络一次性提取全部块，转回原坐标系输出 4326 GeoJSON。"""
        target_srid = get_target_srid()
        clip_selects = []
        clip_params = {}
        for index, bounds in enumerate(strips):
            clip_selects.append(
                f"SELECT {index} AS part_no, "
                f"ST_MakeEnvelope(:clip_{index}_l, :clip_{index}_b, :clip_{index}_r, :clip_{index}_t, {target_srid}) AS geom"
            )
            clip_params[f"clip_{index}_l"] = bounds["left"]
            clip_params[f"clip_{index}_b"] = bounds["bottom"]
            clip_params[f"clip_{index}_r"] = bounds["right"]
            clip_params[f"clip_{index}_t"] = bounds["top"]
        stmt = text(
            f"""
            WITH src AS ({source_sql}),
            rot AS (SELECT ST_Rotate(src.geom, :rot, :px, :py) AS geom FROM src),
            clips AS (
                {" UNION ALL ".join(clip_selects)}
            ),
            stripped AS (
                SELECT
                    clips.part_no,
                    ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_Intersection(rot.geom, clips.geom)), 3)) AS geom
                FROM rot CROSS JOIN clips
                UNION ALL
                SELECT
                    (SELECT COUNT(*) FROM clips) AS part_no,
                    ST_Multi(ST_CollectionExtract(ST_MakeValid(
                        ST_Difference(rot.geom, (SELECT ST_Collect(geom) FROM clips))
                    ), 3)) AS geom
                FROM rot
            )
            SELECT
                part_no,
                -- 15 位小数：默认 9 位（每顶点约 0.1mm）在大地块上会累积 ~0.02㎡
                -- 的面积损失，超出 0.01㎡ 的面积勾稽闸门，必须提高输出精度。
                ST_AsGeoJSON(ST_Transform(ST_Rotate(geom, :rot_back, :px, :py), 4326), 15) AS geojson,
                ST_Area(geom) AS area_sqm,
                ROUND(CAST(ST_Area(geom) / 666.6666667 AS numeric), 6) AS area_mu
            FROM stripped
            WHERE geom IS NOT NULL
              AND NOT ST_IsEmpty(geom)
            ORDER BY part_no
            """
        )
        rows = db.execute(
            stmt,
            {
                **params,
                **rot_params,
                "rot_back": -rot_params["rot"],
                **clip_params,
                "rest_l": rest_bounds["left"],
                "rest_b": rest_bounds["bottom"],
                "rest_r": rest_bounds["right"],
                "rest_t": rest_bounds["top"],
            },
        ).mappings().all()
        parts: list[dict] = []
        for row in rows:
            geometry = self._parse_geojson_text(row["geojson"])
            if not geometry:
                continue
            area_sqm = float(row["area_sqm"] or 0)
            if area_sqm <= 0:
                continue
            parts.append({
                "geometry": geometry,
                "areaSqm": area_sqm,
                "areaMu": float(row["area_mu"] or 0),
            })
        return parts