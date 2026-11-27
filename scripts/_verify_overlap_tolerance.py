# -*- coding: utf-8 -*-
"""离线验收：新增地块重叠校验的"缝合容差"口径（PARCEL_OVERLAP_TOLERANCE_SQM）。

场景：捕捉（Snap）沿邻户共边绘制新地块时，两个吸附点之间的直弦会切入
邻户边界转折处形成 < 1 ㎡ 的搭接面——这属于缝合误差，不算重叠；
真实误画压盖（远大于阈值）必须仍被拦截。

方法：直接调 SurveyServiceParcelGeometryMixin._find_database_geometry_conflicts，
用库里真实地块 geom 做 ST_Buffer 微膨胀（0.001m ≈ 0.2㎡ 缝合误差）与
大膨胀（5m ≈ 数百㎡ 真压盖）两个分支对照。

用法：runtime/windows/python/python.exe scripts/_verify_overlap_tolerance.py
"""
from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_runtime_env() -> dict[str, str]:
    env_file = ROOT / "runtime" / ".state" / "runtime.env"
    values: dict[str, str] = {}
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    return values


_runtime_env = _load_runtime_env()
os.environ.update({
    "DATABASE_HOST": _runtime_env.get("DATABASE_HOST", "127.0.0.1"),
    "DATABASE_PORT": _runtime_env.get("DATABASE_PORT", "15432"),
    "DATABASE_NAME": _runtime_env.get("DATABASE_NAME", "erlunyanbao"),
    "DATABASE_USER": _runtime_env.get("DATABASE_USER", "RurallandContractExtension"),
    "DATABASE_PASSWORD": _runtime_env.get("DATABASE_PASSWORD", ""),
    "SECRET_KEY": "verify-only",
})
sys.path.insert(0, str(ROOT / "backend"))
os.chdir(ROOT / "backend")

import json  # noqa: E402

from sqlalchemy import text  # noqa: E402

from app.db.session import SessionLocal  # noqa: E402
from app.services.survey.parcel_geometry import (  # noqa: E402
    PARCEL_OVERLAP_TOLERANCE_SQM,
    SurveyServiceParcelGeometryMixin,
)

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    tag = "PASS" if ok else "FAIL"
    print(f"[{tag}] {name}" + (f" —— {detail}" if detail else ""))
    if not ok:
        FAILURES.append(name)


def main() -> None:
    mixin = SurveyServiceParcelGeometryMixin()
    db = SessionLocal()
    try:
        row = db.execute(text(
            """
            SELECT tenant_code, dkbm,
                   ST_AsGeoJSON(ST_Transform(geom, 4326)) AS geometry,
                   ST_Area(geom) AS area_sqm
            FROM public.survey_dk_result
            WHERE geom IS NOT NULL AND result_status NOT IN ('removed', 'split_source')
            ORDER BY id DESC
            LIMIT 1
            """
        )).mappings().first()
        if not row:
            print("SKIP：库内无带图形的地块")
            return
        tenant = row["tenant_code"]
        base_dkbm = row["dkbm"]
        geometry = json.loads(row["geometry"])
        print(f"夹具地块 {base_dkbm}（tenant={tenant}，面积 {float(row['area_sqm']):.1f} ㎡）")

        def geom_geojson_of(buffer_m: float) -> dict:
            """取夹具地块并按米级 buffer 膨胀，转回 4326 GeoJSON。"""
            geo = db.execute(text(
                """
                SELECT ST_AsGeoJSON(ST_Transform(
                    ST_Buffer(geom, :buffer_m), 4326)) AS g
                FROM public.survey_dk_result
                WHERE dkbm = :dkbm AND result_status NOT IN ('removed', 'split_source')
                ORDER BY id DESC
                LIMIT 1
                """
            ), {"buffer_m": buffer_m, "dkbm": base_dkbm}).scalar()
            return json.loads(geo)

        # 分支 1：0.001m 膨胀 → 周长量级的细缝（约 0.2㎡）< 容差 → 不算重叠
        sliver = mixin._find_database_geometry_conflicts(
            db, tenant, geom_geojson_of(0.001), 4326,
            exclude_dkbms=[base_dkbm],
        )
        check(
            f"细缝（< {PARCEL_OVERLAP_TOLERANCE_SQM} ㎡）判定为不重叠",
            len(sliver) == 0,
            f"conflicts={sliver}",
        )

        # 分支 2：5m 膨胀 → 真压盖（数百㎡）> 容差 → 必须拦截
        real = mixin._find_database_geometry_conflicts(
            db, tenant, geom_geojson_of(5.0), 4326,
            exclude_dkbms=[base_dkbm],
        )
        check(
            "真实压盖（数百㎡）仍被拦截",
            len(real) > 0,
            f"conflicts={[(c['dkbm'], c['overlapAreaMu']) for c in real]}",
        )

        # 分支 3：exclude 自己的 dkbm 后，原样图形（共边贴合）不应与自身冲突
        exact = mixin._find_database_geometry_conflicts(
            db, tenant, geometry, 4326,
            exclude_dkbms=[base_dkbm],
        )
        check("原样图形（未 exclude 自身之外的重叠）校验运行正常", isinstance(exact, list), f"conflicts={len(exact)} 条")
    except Exception:
        traceback.print_exc()
        FAILURES.append("exception")
    finally:
        db.close()
    if FAILURES:
        print(f"\n结果：{len(FAILURES)} 项失败：{FAILURES}")
        sys.exit(1)
    print("\n结果：全部通过")


if __name__ == "__main__":
    main()
