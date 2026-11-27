# -*- coding: utf-8 -*-
"""离线验证：国标包自动发现与配对（inspect_gb_package）。

不连数据库、不读真实 mdb（_read_mdb_region_codes 在无 pyodbc 时返回空，
多 mdb 场景自动退回目录分组兜底 —— 这正是要验证的路径）。

场景：
A. 标准包：单 mdb + DK/JZD/JZX 齐全（另含 1 个应忽略的 CJQY）→ standard=True
B. 缺层包：单 mdb 只有 DK → standard=False, missing=[jzd, jzx]
C. 多区域包：两个 mdb 分目录，各配 DK/JZD/JZX（码配对失败→目录分组兜底）
D. 混乱包：两个 mdb 与矢量全散在根目录 → 全部 unmatched，无 importable 单元
"""
import os
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("DATABASE_PORT", "15432")

from app.services.data_import.gb_package import (  # noqa: E402
    inspect_gb_package,
    serialize_gb_inspection,
)

FAILURES = []


def check(name, cond, detail=""):
    tag = "PASS" if cond else "FAIL"
    print(f"[{tag}] {name} {detail}")
    if not cond:
        FAILURES.append(name)


def touch(root, rel):
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"fake")


def make_pkg(files):
    tmp = tempfile.mkdtemp(prefix="gb_inspect_test_")
    for rel in files:
        touch(tmp, rel)
    return tmp


# ── 场景 A：标准包 ──────────────────────────────────────────────────────────
pkg = make_pkg([
    "权属数据/data.mdb",
    "矢量数据/DK1505262019.shp",
    "矢量数据/JZD1505262019.shp",
    "矢量数据/JZX1505262019.shp",
    "矢量数据/CJQY150526.shp",   # 非三类图层，应忽略
    "矢量数据/DK1505262019.shp", # 重复文件（真实解压不会重名，仅占位）
])
insp = inspect_gb_package(pkg)
check("A.standard", insp["standard"] is True, f"standard={insp['standard']}")
check("A.unit_count", len(insp["units"]) == 1)
check("A.layers", sorted(insp["units"][0]["shp_map"]) == ["dk", "jzd", "jzx"])
check("A.missing", insp["units"][0]["missing_layers"] == [])
check("A.ignored", insp["ignored_shp_count"] == 1, f"ignored={insp['ignored_shp_count']}")
check("A.unmatched_empty", insp["unmatched_shp"] == [])

# ── 场景 B：缺层包（只有 DK）───────────────────────────────────────────────
pkg = make_pkg([
    "data.mdb",
    "DK1505262019.shp",
])
insp = inspect_gb_package(pkg)
check("B.standard", insp["standard"] is False, f"standard={insp['standard']}")
check("B.missing", insp["units"][0]["missing_layers"] == ["jzd", "jzx"])
check("B.importable", insp["units"][0]["importable"] is True)

# ── 场景 C：多区域多 mdb（分目录）──────────────────────────────────────────
pkg = make_pkg([
    "150526/权属数据/a.mdb",
    "150526/矢量数据/DK1505262019.shp",
    "150526/矢量数据/JZD1505262019.shp",
    "150526/矢量数据/JZX1505262019.shp",
    "150527/权属数据/b.mdb",
    "150527/矢量数据/DK1505272019.shp",
    "150527/矢量数据/JZD1505272019.shp",
    "150527/矢量数据/JZX1505272019.shp",
])
insp = inspect_gb_package(pkg)
check("C.standard", insp["standard"] is False, f"standard={insp['standard']}")
check("C.unit_count", len(insp["units"]) == 2, f"units={[u['mdb_rel'] for u in insp['units']]}")
check("C.all_importable", all(u["importable"] for u in insp["units"]))
check("C.no_missing", all(not u["missing_layers"] for u in insp["units"]))
check("C.no_unmatched", insp["unmatched_shp"] == [], f"unmatched={insp['unmatched_shp']}")
rels = {u["mdb_rel"].replace("\\", "/") for u in insp["units"]}
check("C.mdb_paths", rels == {"150526/权属数据/a.mdb", "150527/权属数据/b.mdb"}, f"rels={rels}")

# ── 场景 D：混乱包（多 mdb + 矢量全散根目录）───────────────────────────────
pkg = make_pkg([
    "a.mdb",
    "b.mdb",
    "DK1505262019.shp",
    "JZD1505262019.shp",
])
insp = inspect_gb_package(pkg)
check("D.standard", insp["standard"] is False)
check("D.unit_count", len(insp["units"]) == 2)
check("D.unmatched", sorted(insp["unmatched_shp"]) == ["DK1505262019.shp", "JZD1505262019.shp"], f"unmatched={insp['unmatched_shp']}")
check("D.no_importable", all(not u["importable"] for u in insp["units"]))

# ── 序列化结构（前端消费字段）──────────────────────────────────────────────
s = serialize_gb_inspection(insp)
check("S.keys", set(s) == {"standard", "units", "unmatchedShp", "ignoredShpCount"})
check("S.unit_keys", set(s["units"][0]) == {"mdb", "regionCodes", "layers", "missingLayers", "importable"})
check("S.layers_keys", set(s["units"][0]["layers"]) == {"dk", "jzd", "jzx"})

# ── 场景 E：无 mdb 应 400 ──────────────────────────────────────────────────
from fastapi import HTTPException  # noqa: E402

pkg = make_pkg(["DK1505262019.shp"])
try:
    inspect_gb_package(pkg)
    check("E.no_mdb_400", False, "no exception raised")
except HTTPException as exc:
    check("E.no_mdb_400", exc.status_code == 400, f"status={exc.status_code}")

print()
if FAILURES:
    print(f"FAILED: {len(FAILURES)} -> {FAILURES}")
    sys.exit(1)
print("ALL PASSED")
