"""批量创建地块（大地块分割 → 多户挂接）服务 mixin。

业务口径（2026-12-12 与用户定案）：
- 大地块只作工具输入，不入库；入库的是分割后的 N 个子地块（每户一块）。
- 分配列表即切割顺序，行可增删（增 = 从批次已有承包户挑选）、可调面积；
  Σ分配面积与大地块实测面积之差必须 ≤ 0.01 ㎡（硬闸门）。
- 农户 Excel（.xls，与承包方导入同格式家族）携带身份证号/证件号码：
  证件号精确匹配优先，退回姓名匹配；不自动新建承包户。
- 大地块必须为单个简单 Polygon（自相交 / MultiPolygon 拒绝）；
  与已有地块压盖用 ST_Intersection 面积判（共边贴合不算，见
  ``parcel_geometry.PARCEL_OVERLAP_TOLERANCE_SQM``）。
"""

import logging
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4

import xlrd
from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.survey import (
    SurveyCbfBase,
    SurveyCbfResult,
    SurveyCbdkxxResult,
    SurveyDkResult,
)
from app.models.user import User
from app.services.data_access_service import data_access_service
from app.services.survey.parcel_geometry import SQM_PER_MU
from app.services.survey.parcel_ops import BSM_START, CBDK_YSDM

logger = logging.getLogger(__name__)

#: Σ分配面积 与 大地块实测面积 的允许差值（㎡）。
BATCH_SPLIT_AREA_TOLERANCE_SQM = 0.01
#: 单次批量分割最多户数。
BATCH_SPLIT_MAX_ALLOCATIONS = 100

# 农户分配 Excel 列名别名（小写比对，含全角括号）。
_ALLOCATION_NAME_ALIASES = {"承包方名称", "姓名", "农户", "农户姓名", "承包方", "户主"}
_ALLOCATION_IDCARD_ALIASES = {"身份证号", "证件号码", "证件号", "身份证", "承包方证件号码"}
_ALLOCATION_AREA_ALIASES = {
    "面积", "分配面积", "面积(亩)", "面积（亩）", "分配面积(亩)", "分配面积（亩）",
}


class SurveyServiceBatchSplitMixin:
    # ------------------------------------------------------------------
    # 预览 / 提交
    # ------------------------------------------------------------------

    def preview_batch_split(self, db: Session, batch_id: int, payload: dict, current_user: User) -> dict:
        batch = self._ensure_batch(db, batch_id)
        self._ensure_batch_editable_status(batch, action="批量创建地块")
        prepared = self._batch_split_prepare(db, batch, payload, current_user, check_permissions=True)
        return prepared["summary"]

    def commit_batch_split(self, db: Session, batch_id: int, payload: dict, current_user: User) -> dict:
        batch = self._ensure_batch(db, batch_id)
        self._ensure_batch_editable_status(batch, action="批量创建地块")
        prepared = self._batch_split_prepare(db, batch, payload, current_user, check_permissions=True)
        summary = prepared["summary"]
        if not summary["areaWithinTolerance"]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "分配总面积与大地块实测面积相差 "
                    f"{abs(summary['diffSqm']):.2f} ㎡，超过允许误差（{BATCH_SPLIT_AREA_TOLERANCE_SQM} ㎡）"
                ),
            )
        if summary["overlaps"]:
            codes = "、".join(str(item.get("dkbm") or "-") for item in summary["overlaps"][:3])
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"大地块与已有地块压盖：{codes}",
            )

        rows = prepared["rows"]
        now = datetime.now(timezone.utc)
        name_prefix = str(payload.get("namePrefix") or "分割地块").strip() or "分割地块"
        attrs = payload.get("parcelAttrs") or {}
        syqxz = str(attrs.get("syqxz") or "10")
        dklb = str(attrs.get("dklb") or "10")
        tdlylx = str(attrs.get("tdlylx") or "011")
        dldj = str(attrs.get("dldj") or "01")
        tdyt = str(attrs.get("tdyt") or "1")
        sfjbnt = str(attrs.get("sfjbnt") or "1")
        reason = payload.get("reason")

        codes = self._batch_split_allocate_codes(db, batch, rows)
        next_bsm = db.scalar(
            select(func.max(SurveyDkResult.bsm)).where(SurveyDkResult.bsm.is_not(None))
        )
        next_bsm = max(int(next_bsm or 0) + 1, BSM_START)

        touched_uids: list[str] = []
        created: list[dict] = []
        for index, row in enumerate(rows):
            result = row["result"]
            part = row["part"]
            dkbm = codes[index]
            area_sqm = float(part["areaSqm"])
            scmj = Decimal(str(round(area_sqm, 2)))
            htmjm_mu = (scmj / Decimal(str(SQM_PER_MU))).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            dkmc = (row.get("dkmc") or f"{name_prefix}{index + 1}号")[:50]

            parcel = SurveyDkResult(
                parcel_uid=str(uuid4()),
                bsm=next_bsm,
                ysdm=CBDK_YSDM,
                dkbm=dkbm,
                dkmc=dkmc,
                syqxz=syqxz,
                dklb=dklb,
                tdlylx=tdlylx,
                dldj=dldj,
                tdyt=tdyt,
                sfjbnt=sfjbnt,
                scmj=scmj,
                dkbzxx=f"由大地块批量分割生成（第 {index + 1}/{len(rows)} 块）",
                zjrxm=result.cbfmc,
                survey_status="surveyed",
                result_status="added",
                is_changed=True,
                change_type="add_parcel",
                change_reason=reason,
                initialized_at=now,
            )
            db.add(parcel)
            db.flush()
            self._write_survey_dk_geometry(db, "survey_dk_result", parcel.id, part["geometry"], 4326)

            fbfbm = db.scalars(
                select(SurveyCbdkxxResult.fbfbm).where(
                    SurveyCbdkxxResult.cbfbm == result.cbfbm,
                    SurveyCbdkxxResult.result_status != "removed",
                ).limit(1)
            ).first() or result.cbfbm[:14]
            relation = SurveyCbdkxxResult(
                parcel_info_uid=str(uuid4()),
                dkbm=dkbm,
                fbfbm=fbfbm,
                cbfbm=result.cbfbm,
                cbjyqqdfs="001",
                htmj=float(scmj),
                cbhtbm="",
                cbjyqzbm="",
                htmjm=htmjm_mu,
                survey_status="surveyed",
                result_status="added",
                is_changed=True,
                change_type="add_parcel",
                change_reason=reason,
                initialized_at=now,
            )
            db.add(relation)

            task = self._get_task(db, batch.id, result.contractor_uid)
            if task:
                task.has_change = True
                task.change_count = (task.change_count or 0) + 1
                task.investigated_at = now
            result.investigated_at = now

            self._create_change_record(
                db, batch.id, result.contractor_uid, result.cbfbm,
                change_type="add_parcel",
                before_summary={},
                after_summary={
                    "action": "add_parcel",
                    "dkbm": dkbm,
                    "scmj": float(scmj),
                    "batchSplit": True,
                    "batchSplitIndex": index + 1,
                    "batchSplitTotal": len(rows),
                },
                reason=reason,
                current_user=current_user, now=now,
            )
            created.append({
                "index": index + 1,
                "dkbm": dkbm,
                "dkmc": dkmc,
                "cbfbm": result.cbfbm,
                "cbfmc": result.cbfmc,
                "contractorUid": result.contractor_uid,
                "scmj": float(scmj),
            })
            next_bsm += 1
            touched_uids.append(result.contractor_uid)

        self._rebuild_contractor_diffs(
            db, batch.id, touched_uids,
            change_ids={uid: None for uid in touched_uids},
        )
        db.commit()
        logger.info(
            "survey.commit_batch_split batch_id=%s created=%s big_area_sqm=%.2f",
            batch_id, len(created), summary["bigParcelAreaSqm"],
        )
        # 图层自愈：新地块要进 WMTS 瓦片必须清掉 GWC 旧缓存（与导入收口同口径：
        # 补发布 → 重算 bbox → 固定 gridSubset → truncate；GeoServer 未启动整体跳过，
        # 失败只记日志不阻断提交结果）。
        try:
            from app.services.geoserver_service import geoserver_service

            geoserver_service.refresh_after_data_change()
        except Exception:  # noqa: BLE001 —— 图层刷新失败不阻断提交
            logger.exception("批量创建地块后刷新 GeoServer 图层失败（batch=%s）", batch_id)
        return {"createdCount": len(created), "parcels": created}

    # ------------------------------------------------------------------
    # 公共计算（预览与提交同源，保证「界面给不给点」与「接口拦不拦」一致）
    # ------------------------------------------------------------------

    def _batch_split_prepare(
        self, db: Session, batch, payload: dict, current_user: User, *, check_permissions: bool
    ) -> dict:
        geometry = payload.get("bigParcelGeometry")
        if not geometry:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="大地块图形不能为空")
        src_srid = int(payload.get("bigParcelGeometrySrid") or 4326)
        allocations = payload.get("allocations") or []
        if not allocations:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="农户分配列表不能为空")
        if len(allocations) > BATCH_SPLIT_MAX_ALLOCATIONS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"单次批量分割最多 {BATCH_SPLIT_MAX_ALLOCATIONS} 户",
            )
        uids = [str(item.get("contractorUid") or "").strip() for item in allocations]
        if any(not uid for uid in uids):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="每条分配必须指定承包户")
        # 同一承包户允许出现多行（如一户分得多块），每行独立取号建地块。

        targets_sqm = []
        for item in allocations:
            area_mu = float(item.get("areaMu") or 0)
            if area_mu <= 0:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="每户分配面积必须大于 0")
            targets_sqm.append(area_mu * SQM_PER_MU)

        # 末户承接剩余面积：只按前 N-1 户的面积下刀，末块面积 = 大地块 - 前述累计。
        parts_result = self._split_geojson_multi_by_direction(
            db, geometry, src_srid, payload.get("direction") or {}, targets_sqm[:-1]
        )
        big_area_sqm = float(parts_result["sourceAreaSqm"])
        allocated_sqm = sum(targets_sqm)
        diff_sqm = big_area_sqm - allocated_sqm

        rows = []
        for index, allocation in enumerate(allocations):
            result = self._get_result(db, batch.id, uids[index])
            if check_permissions:
                data_access_service.ensure_code_in_scope(current_user, result.cbfbm, detail="out of scope")
                self.ensure_task_write_permission(db, batch, result, current_user)
            part = parts_result["parts"][index]
            rows.append({
                "index": index,
                "contractorUid": result.contractor_uid,
                "cbfbm": result.cbfbm,
                "cbfmc": result.cbfmc,
                "areaMu": float(allocations[index].get("areaMu")),
                "dkmc": str(allocations[index].get("dkmc") or "").strip()[:50],
                "part": part,
                "result": result,
            })

        overlaps = self._find_database_geometry_conflicts(
            db, batch.tenant_code, self._normalize_geojson_geometry(geometry), src_srid
        )
        area_within = abs(diff_sqm) <= BATCH_SPLIT_AREA_TOLERANCE_SQM
        part_rows = []
        for row in rows:
            part = row["part"]
            part_rows.append({
                "index": row["index"] + 1,
                "contractorUid": row["contractorUid"],
                "cbfbm": row["cbfbm"],
                "cbfmc": row["cbfmc"],
                "allocatedAreaMu": row["areaMu"],
                "partAreaSqm": round(float(part["areaSqm"]), 4),
                "partAreaMu": round(float(part["areaMu"]), 4),
                "deviationSqm": round(float(part["areaSqm"]) - row["areaMu"] * SQM_PER_MU, 4),
                # 预览需要子块 GeoJSON（4326）供前端着色；提交路径不消费该字段。
                "geometry": part.get("geometry"),
            })
        summary = {
            "bigParcelAreaSqm": round(big_area_sqm, 4),
            "bigParcelAreaMu": round(big_area_sqm / SQM_PER_MU, 6),
            "allocatedAreaSqm": round(allocated_sqm, 4),
            "allocatedAreaMu": round(allocated_sqm / SQM_PER_MU, 6),
            "diffSqm": round(diff_sqm, 4),
            "diffMu": round(diff_sqm / SQM_PER_MU, 6),
            "areaWithinTolerance": area_within,
            "overlaps": overlaps,
            "valid": area_within and not overlaps,
            "parts": part_rows,
        }
        return {
            "summary": summary,
            "rows": rows,
            "batch": batch,
            "srcSrid": src_srid,
        }

    def _batch_split_allocate_codes(self, db: Session, batch, rows: list[dict]) -> list[str]:
        """按承包户前缀（组代码 / 承包方前 14 位）从库内最大序号往后连续取码。"""
        counters: dict[str, int] = {}
        for row in rows:
            result = row["result"]
            prefix = (result.group_region_code or result.cbfbm[:14] or batch.region_code or "")[:14]
            if not prefix:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"承包户 {result.cbfmc or result.cbfbm} 缺少地块编码前缀，无法生成地块编码",
                )
            if prefix in counters:
                continue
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
                suffix = text[len(prefix): len(prefix) + 5]
                if suffix.isdigit():
                    max_sequence = max(max_sequence, int(suffix))
            counters[prefix] = max_sequence

        codes = []
        used: set[str] = set()
        for row in rows:
            result = row["result"]
            prefix = (result.group_region_code or result.cbfbm[:14] or batch.region_code or "")[:14]
            counters[prefix] += 1
            code = f"{prefix}{counters[prefix]:05d}"
            while code in used:
                counters[prefix] += 1
                code = f"{prefix}{counters[prefix]:05d}"
            used.add(code)
            codes.append(code)
        return codes

    # ------------------------------------------------------------------
    # 农户分配 Excel 预览（.xls，与承包方导入同格式；不入库）
    # ------------------------------------------------------------------

    def preview_batch_allocation_xls(self, db: Session, batch_id: int, current_user: User, content: bytes) -> dict:
        batch = self._ensure_batch(db, batch_id)
        data_access_service.ensure_region_filter_in_scope(
            current_user, batch.region_code, detail="当前批次区域不在操作范围内"
        )
        rows, warnings = self._parse_allocation_xls(content)
        contractors = self._batch_split_batch_contractors(db, batch)
        resolved = []
        for row in rows:
            resolved.append({**row, **self._match_allocation_contractor(row, contractors)})
        matched_count = sum(1 for item in resolved if item["matched"])
        return {
            "rows": resolved,
            "warnings": warnings,
            "matchedCount": matched_count,
            "unmatchedCount": sum(1 for item in resolved if not item["matched"]),
            "batchContractorCount": len(contractors),
        }

    def _batch_split_batch_contractors(self, db: Session, batch) -> list[dict]:
        """批次内承包户清单（base 按 batch_id → result 取现势），供匹配与手工挑选。"""
        base_uids = db.scalars(
            select(SurveyCbfBase.contractor_uid).where(
                SurveyCbfBase.tenant_code == batch.tenant_code,
                SurveyCbfBase.batch_id == batch.id,
            )
        ).all()
        if not base_uids:
            return []
        results = db.scalars(
            select(SurveyCbfResult)
            .where(
                SurveyCbfResult.tenant_code == batch.tenant_code,
                SurveyCbfResult.contractor_uid.in_(base_uids),
                SurveyCbfResult.result_status.notin_(("removed", "cancelled")),
            )
            .order_by(SurveyCbfResult.id.desc())
        ).all()
        seen: set[str] = set()
        contractors: list[dict] = []
        for result in results:
            if result.contractor_uid in seen:
                continue
            seen.add(result.contractor_uid)
            contractors.append({
                "contractorUid": result.contractor_uid,
                "cbfbm": result.cbfbm,
                "cbfmc": result.cbfmc,
                "cbfzjhm": result.cbfzjhm or "",
            })
        return contractors

    @staticmethod
    def _match_allocation_contractor(row: dict, contractors: list[dict]) -> dict:
        """证件号精确匹配优先，退回姓名匹配；多命中 → ambiguous，零命中 → unmatched。"""
        idcard = str(row.get("idcard") or "").strip()
        name = str(row.get("name") or "").strip()
        candidates: list[dict] = []
        matched_by = ""
        if idcard:
            candidates = [item for item in contractors if str(item.get("cbfzjhm") or "").strip() == idcard]
            if candidates:
                matched_by = "idcard"
        if not candidates and name:
            candidates = [item for item in contractors if str(item.get("cbfmc") or "").strip() == name]
            if candidates:
                matched_by = "name"
        matched = len(candidates) == 1
        return {
            "matched": matched,
            "ambiguous": len(candidates) > 1,
            "matchedBy": matched_by,
            "contractorUid": candidates[0]["contractorUid"] if matched else "",
            "candidates": candidates[:10],
        }

    @staticmethod
    def _parse_allocation_xls(content: bytes) -> tuple[list[dict], list[str]]:
        """解析农户分配 .xls：表头定位（前 20 行内）→ 数据行提取。面积单位为亩。"""
        warnings: list[dict] = []
        rows: list[dict] = []
        try:
            try:
                book = xlrd.open_workbook(file_contents=content, formatting_info=True)
            except Exception:
                book = xlrd.open_workbook(file_contents=content)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Excel 解析失败，请上传 .xls 文件",
            ) from exc
        sheet = book.sheet_by_index(0)
        header_row_index = -1
        name_col = idcard_col = area_col = -1
        for row_index in range(min(sheet.nrows, 20)):
            values = [str(sheet.cell_value(row_index, col)).strip() for col in range(sheet.ncols)]
            normalized = [value.replace("：", ":").replace(" ", "").lower() for value in values]
            name_idx = next((i for i, v in enumerate(normalized) if v in _ALLOCATION_NAME_ALIASES), -1)
            area_idx = next((i for i, v in enumerate(normalized) if v in _ALLOCATION_AREA_ALIASES), -1)
            if name_idx >= 0 and area_idx >= 0:
                header_row_index = row_index
                name_col = name_idx
                area_col = area_idx
                idcard_col = next(
                    (i for i, v in enumerate(normalized) if v in _ALLOCATION_IDCARD_ALIASES), -1
                )
                break
        if header_row_index < 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="未找到表头行：需要「姓名/承包方名称」与「面积(亩)」两列（身份证号列可选）",
            )
        for row_index in range(header_row_index + 1, sheet.nrows):
            name = str(sheet.cell_value(row_index, name_col)).strip() if name_col >= 0 else ""
            area_raw = sheet.cell_value(row_index, area_col) if area_col >= 0 else ""
            idcard = (
                str(sheet.cell_value(row_index, idcard_col)).strip()
                if 0 <= idcard_col < sheet.ncols else ""
            )
            if not name and area_raw in ("", None) and not idcard:
                continue
            try:
                area_value = float(area_raw)
            except (TypeError, ValueError):
                area_value = None
            if not name:
                warnings.append({"row": row_index + 1, "message": "姓名为空，跳过"})
                continue
            if area_value is None or area_value <= 0:
                warnings.append({"row": row_index + 1, "message": f"面积无效：{area_raw}，跳过"})
                continue
            rows.append({
                "rowIndex": row_index + 1,
                "name": name,
                "idcard": idcard,
                "areaMu": round(area_value, 6),
            })
        if not rows:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Excel 中没有解析到有效的分配行",
            )
        return rows, warnings
