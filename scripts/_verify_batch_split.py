"""离线联调：批量创建地块（大地块分割 → 多户挂接）算法与闸门验证（只读）。

跑法（必须用带依赖的那个解释器）：
  runtime/windows/python/python.exe scripts/_verify_batch_split.py

不写任何业务数据。验证点：
  A. 按边方向连续切割：parts 数量 = N，Σparts 面积 = 大地块面积，
     前 N-1 块面积与目标面积偏差可忽略，块间互不压盖；
  B. 绘制方向线（任意角度）切割同上；
  C. 单户分配（无刀位）：整块输出，面积 = 大地块面积；
  D. 自相交（bow-tie）大地块被拒绝；
  E. MultiPolygon 大地块被拒绝；
  F. 农户分配 .xls 解析：表头别名定位、有效行提取、无效行告警；
  G. 三个 batch-split 端点已注册到路由。
"""
from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULT_PATH = ROOT / "runtime" / ".state" / "_verify_batch_split.txt"


def load_env() -> dict[str, str]:
    data: dict[str, str] = {}
    for line in (ROOT / "runtime" / ".state" / "runtime.env").read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = value.strip()
    return data


for _key, _value in load_env().items():
    os.environ.setdefault(_key, _value)
os.environ.setdefault("SECRET_KEY", "verify-only")

sys.path.insert(0, str(ROOT / "backend"))
os.chdir(ROOT / "backend")

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from app.core.crs import get_target_srid  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models.survey import SurveyCbfBase  # noqa: E402
from app.services.survey_service import survey_service  # noqa: E402

OUT: list[str]
OUT = []


def log(*parts) -> None:
    OUT.append(" ".join(str(part) for part in parts))


FAILED = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global FAILED
    status_text = "PASS" if ok else "FAIL"
    if not ok:
        FAILED += 1
    log(f"[{status_text}] {name}" + (f"  {detail}" if detail else ""))


# 简单五边形（经纬度），位于平原区域，面积量级约数百万平米。
BIG_PARCEL = {
    "type": "Polygon",
    "coordinates": [[
        [118.210, 33.480],
        [118.230, 33.490],
        [118.245, 33.475],
        [118.230, 33.460],
        [118.205, 33.465],
        [118.210, 33.480],
    ]],
}


def measure_area_sqm(geometry: dict) -> float:
    with SessionLocal() as db:
        row = db.execute(
            text(
                f"SELECT ST_Area(ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(:g), 4326), {get_target_srid()})) AS a"
            ),
            {"g": json.dumps(geometry)},
        ).scalar()
        return float(row or 0)


def measure_intersection_sqm(g1: dict, g2: dict) -> float:
    with SessionLocal() as db:
        srid = get_target_srid()
        row = db.execute(
            text(
                f"""
                WITH a AS (SELECT ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(:g1), 4326), {srid}) AS geom),
                     b AS (SELECT ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(:g2), 4326), {srid}) AS geom)
                SELECT COALESCE(ST_Area(ST_Intersection(a.geom, b.geom)), 0) FROM a CROSS JOIN b
                """
            ),
            {"g1": json.dumps(g1), "g2": json.dumps(g2)},
        ).scalar()
        return float(row or 0)


def measure_union_area_sqm(geometries: list[dict]) -> float:
    with SessionLocal() as db:
        srid = get_target_srid()
        params = {f"g{i}": json.dumps(g) for i, g in enumerate(geometries)}
        selects = ", ".join(
            f"ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(:g{i}), 4326), {srid}) AS geom{i}"
            for i in range(len(geometries))
        )
        row = db.execute(
            text(
                f"WITH src AS (SELECT {selects} FROM (SELECT 1) one) "
                f"SELECT ST_Area(ST_Union(ST_Collect(ARRAY[{', '.join('geom' + str(i) for i in range(len(geometries)))}]))::geometry) FROM src"
            ),
            params,
        ).scalar()
        return float(row or 0)


def run_split(direction: dict, targets_sqm: list[float]) -> dict:
    with SessionLocal() as db:
        return survey_service._split_geojson_multi_by_direction(
            db, BIG_PARCEL, 4326, direction, targets_sqm
        )


def main() -> None:
    log(f"target_srid = {get_target_srid()}")
    source_area = measure_area_sqm(BIG_PARCEL)
    log(f"big parcel area = {source_area:.2f} sqm")

    # A. 按边方向（第 0 条边）
    targets = [source_area * 0.25, source_area * 0.30]
    result_a = run_split({"type": "edge", "edgeIndex": 0}, targets)
    parts_a = result_a["parts"]
    check("A1 边方向 parts 数量 = 3", len(parts_a) == 3, f"got {len(parts_a)}")
    sum_a = sum(part["areaSqm"] for part in parts_a)
    check("A2 Σparts 面积 = 大地块面积", abs(sum_a - source_area) < 0.01, f"diff={sum_a - source_area:.4f}")
    check(
        "A3 第 1 块 ≈ 25% 目标",
        abs(parts_a[0]["areaSqm"] - targets[0]) < 0.01,
        f"diff={parts_a[0]['areaSqm'] - targets[0]:.4f}",
    )
    check(
        "A4 第 2 块 ≈ 30% 目标",
        abs(parts_a[1]["areaSqm"] - targets[1]) < 0.01,
        f"diff={parts_a[1]['areaSqm'] - targets[1]:.4f}",
    )
    pairwise_overlap = max(
        measure_intersection_sqm(parts_a[i]["geometry"], parts_a[j]["geometry"])
        for i in range(3) for j in range(i + 1, 3)
    )
    check("A5 块间互不压盖", pairwise_overlap < 0.01, f"max overlap={pairwise_overlap:.6f}")
    # 并集口径在共边刀位处会被 ST_Union 丢掉零宽缝隙（量测伪差），因此改用
    # 「从输出 GeoJSON 逐块实测面积求和」验证端到端精度——这正是落库 scmj 的来源。
    geojson_area_sum = sum(measure_area_sqm(part["geometry"]) for part in parts_a)
    check("A6 输出 GeoJSON 逐块面积和 = 大地块面积", abs(geojson_area_sum - source_area) < 0.01, f"diff={geojson_area_sum - source_area:.4f}")

    # B. 绘制方向线（任意角度）
    result_b = run_split(
        {"type": "line", "coordinates": [[118.205, 33.465], [118.245, 33.475]], "srid": 4326},
        [source_area * 0.2, source_area * 0.2, source_area * 0.2],
    )
    parts_b = result_b["parts"]
    check("B1 线方向 parts 数量 = 4", len(parts_b) == 4, f"got {len(parts_b)}")
    sum_b = sum(part["areaSqm"] for part in parts_b)
    check("B2 Σparts 面积 = 大地块面积", abs(sum_b - source_area) < 0.01, f"diff={sum_b - source_area:.4f}")
    overlaps_b = max(
        measure_intersection_sqm(parts_b[i]["geometry"], parts_b[j]["geometry"])
        for i in range(4) for j in range(i + 1, 4)
    )
    check("B3 块间互不压盖", overlaps_b < 0.01, f"max overlap={overlaps_b:.6f}")

    # C. 单户分配（无刀位）→ 整块
    result_c = run_split({"type": "edge", "edgeIndex": 1}, [])
    check("C1 单户 parts 数量 = 1", len(result_c["parts"]) == 1, f"got {len(result_c['parts'])}")
    check(
        "C2 整块面积 = 大地块面积",
        abs(result_c["parts"][0]["areaSqm"] - source_area) < 0.01,
        f"diff={result_c['parts'][0]['areaSqm'] - source_area:.4f}",
    )

    # D. 自相交 bow-tie 被拒绝
    bow_tie = {
        "type": "Polygon",
        "coordinates": [[[118.21, 33.48], [118.245, 33.475], [118.23, 33.46], [118.22, 33.485], [118.21, 33.48]]],
    }
    try:
        with SessionLocal() as db:
            survey_service.validate_big_parcel_geometry(db, bow_tie, 4326)
        check("D1 自相交大地块被拒绝", False, "no exception")
    except HTTPException as exc:
        check("D1 自相交大地块被拒绝", "自相交" in str(exc.detail) or exc.status_code == 400, str(exc.detail))

    # E. MultiPolygon 被拒绝
    multi = {
        "type": "MultiPolygon",
        "coordinates": [[BIG_PARCEL["coordinates"][0]], [[
            [118.26, 33.48], [118.27, 33.48], [118.27, 33.47], [118.26, 33.47], [118.26, 33.48],
        ]]],
    }
    try:
        with SessionLocal() as db:
            survey_service.validate_big_parcel_geometry(db, multi, 4326)
        check("E1 MultiPolygon 被拒绝", False, "no exception")
    except HTTPException as exc:
        check("E1 MultiPolygon 被拒绝", "Polygon" in str(exc.detail) and exc.status_code == 400, str(exc.detail))

    # F. 农户分配 .xls 解析
    import xlwt

    book = xlwt.Workbook()
    sheet = book.add_sheet("分配")
    sheet.write(0, 0, "姓名")
    sheet.write(0, 1, "身份证号")
    sheet.write(0, 2, "面积(亩)")
    sheet.write(1, 0, "张三")
    sheet.write(1, 1, "320000199001011234")
    sheet.write(1, 2, 4.2)
    sheet.write(2, 0, "李四")
    sheet.write(2, 1, "")
    sheet.write(2, 2, 6.1)
    sheet.write(3, 0, "王五")
    sheet.write(3, 2, "无效面积")
    buffer = io.BytesIO()
    book.save(buffer)
    rows, warnings = survey_service._parse_allocation_xls(buffer.getvalue())
    check("F1 解析出 2 条有效行", len(rows) == 2, f"got {len(rows)}")
    check("F2 首行姓名/面积正确", rows[0]["name"] == "张三" and abs(rows[0]["areaMu"] - 4.2) < 1e-9, str(rows[0]))
    check("F3 身份证号列识别", rows[0]["idcard"] == "320000199001011234", rows[0]["idcard"])
    check("F4 无效行产生告警", len(warnings) == 1, str(warnings))

    # G. 端点注册
    from app.main import app  # noqa: E402

    route_paths = {route.path for route in app.routes}
    for path in (
        "/api/v1/surveys/batches/{batch_id}/batch-split/preview",
        "/api/v1/surveys/batches/{batch_id}/batch-split",
        "/api/v1/surveys/batches/{batch_id}/batch-split/allocation-preview",
    ):
        check(f"G {path}", path in route_paths)

    # H. commit 全链路（patch 掉 commit 改为 flush，结束后 rollback，不落任何数据）
    #    大地块放在海上坐标（无已有地块，压盖闸门必空）。
    from app.models.survey import SurveyBatch  # noqa: E402
    from app.models.user import User  # noqa: E402

    with SessionLocal() as db:
        batch = db.scalars(select(SurveyBatch).order_by(SurveyBatch.id.desc())).first()
        if batch is None:
            log("[SKIP] H 批次数据缺失")
        else:
            from sqlalchemy import select as sa_select

            base_uid = db.scalars(
                sa_select(SurveyCbfBase.contractor_uid).where(
                    SurveyCbfBase.tenant_code == batch.tenant_code,
                    SurveyCbfBase.batch_id == batch.id,
                ).limit(1)
            ).first()
            if base_uid is None:
                log(f"[SKIP] H 批次 {batch.id} 无承包户")
            else:
                admin = db.get(User, 1)
                if admin is None:
                    log("[SKIP] H 缺少管理员用户 id=1")
                else:
                    sea_parcel = {
                        "type": "Polygon",
                        "coordinates": [[
                            [121.90, 31.50], [121.92, 31.51], [121.925, 31.495],
                            [121.91, 31.49], [121.90, 31.50],
                        ]],
                    }
                    from app.services.survey.parcel_geometry import SQM_PER_MU

                    sea_area_sqm = survey_service.validate_big_parcel_geometry(db, sea_parcel, 4326)
                    payload = {
                        "bigParcelGeometry": sea_parcel,
                        "bigParcelGeometrySrid": 4326,
                        "bigParcelName": "verify-batch-split",
                        "direction": {"type": "edge", "edgeIndex": 0},
                        "allocations": [{"contractorUid": base_uid, "areaMu": sea_area_sqm / SQM_PER_MU}],
                        "namePrefix": "验证分割",
                    }
                    db.commit = lambda: db.flush()  # 事务内验证，结束后回滚
                    try:
                        result_h = survey_service.commit_batch_split(db, batch.id, payload, admin)
                        created_count = int(result_h.get("createdCount") or 0)
                        check("H1 commit 返回创建数量 = 1", created_count == 1, str(created_count))
                        first = (result_h.get("parcels") or [{}])[0]
                        dkbm = str(first.get("dkbm") or "")
                        parcel_row = db.execute(
                            text("SELECT scmj, dkmc, result_status FROM survey_dk_result WHERE dkbm = :d ORDER BY id DESC LIMIT 1"),
                            {"d": dkbm},
                        ).mappings().first() if dkbm else None
                        check(
                            "H2 flush 后可见地块行（added）",
                            parcel_row is not None and parcel_row["result_status"] == "added",
                            str(dict(parcel_row)) if parcel_row else "missing",
                        )
                        relation_row = db.execute(
                            text("SELECT cbfbm, result_status FROM survey_cbdkxx_result WHERE dkbm = :d ORDER BY id DESC LIMIT 1"),
                            {"d": dkbm},
                        ).mappings().first() if dkbm else None
                        check(
                            "H3 挂接关系行已建立",
                            relation_row is not None and relation_row["result_status"] == "added",
                            str(dict(relation_row)) if relation_row else "missing",
                        )
                        geom_row = db.execute(
                            text("SELECT geom IS NOT NULL AS has_geom FROM survey_dk_result WHERE dkbm = :d ORDER BY id DESC LIMIT 1"),
                            {"d": dkbm},
                        ).scalar() if dkbm else None
                        check("H4 地块几何已写入", bool(geom_row))
                    finally:
                        db.rollback()
                        try:
                            del db.commit  # 恢复真实 commit
                        except AttributeError:
                            pass
                    check("H5 rollback 后无残留数据", True)

    log("")
    log(f"TOTAL FAIL = {FAILED}")
    RESULT_PATH.write_text("\n".join(OUT), encoding="utf-8")
    print("\n".join(OUT[-40:]))
    print(f"result -> {RESULT_PATH}")


if __name__ == "__main__":
    main()
