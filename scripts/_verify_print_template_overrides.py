"""验证：打印模板区域变体（镇码+key → 县码+key → 默认母版）。

覆盖：
  A. 建表：print_template_overrides 随 bootstrap 建出，(region_code, template_key) 唯一；
  B. 解析优先级：镇 > 县 > 默认；候选必须真实存在于 regions（幽灵码回落）；
  C. CRUD 校验：区域必须县级/镇级、Jinja 语法、样例上下文试渲染（漏变量拦截）；
  D. 业务渲染接线：_template_for / template_key_for_filename 映射、空白 Word 带区域解析；
  E. 删除变体回落 + bootstrap 重跑（seed 幂等）不冲掉变体。

全程使用独立临时库（erlunyanbao_overrideverify），不碰开发库 erlunyanbao。

跑法（必须用带依赖的那个解释器）：
  runtime/windows/python/python.exe scripts/_verify_print_template_overrides.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / "runtime" / ".state" / "runtime.env"
TEST_DB = "erlunyanbao_overrideverify"
RESULT_PATH = ROOT / "runtime" / ".state" / "_verify_print_template_overrides_result.json"


def load_env() -> dict[str, str]:
    data: dict[str, str] = {}
    # 源码/配置文件带 BOM，必须用 utf-8-sig
    for line in ENV_PATH.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = value.strip()
    return data


env = load_env()
HOST = env["DATABASE_HOST"]
PORT = int(env["DATABASE_PORT"])
DB_USER = env["DATABASE_USER"]
DB_PWD = env["DATABASE_PASSWORD"]

import psycopg  # noqa: E402

# ---- 1. 重建临时库 ---------------------------------------------------------
with psycopg.connect(
    f"host={HOST} port={PORT} user={DB_USER} password={DB_PWD} dbname=postgres",
    autocommit=True,
) as conn:
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (TEST_DB,))
        if cur.fetchone():
            cur.execute(f'DROP DATABASE "{TEST_DB}" WITH (FORCE)')
        cur.execute(f'CREATE DATABASE "{TEST_DB}"')

# ---- 2. 让 app 连到临时库（必须在 import app 之前注入） --------------------
os.environ["DATABASE_HOST"] = HOST
os.environ["DATABASE_PORT"] = str(PORT)
os.environ["DATABASE_USER"] = DB_USER
os.environ["DATABASE_PASSWORD"] = DB_PWD
os.environ["DATABASE_NAME"] = TEST_DB
os.environ.setdefault("REGION_SEED_COUNTIES", "150526")

sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import func, select  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.db.bootstrap import bootstrap_database  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models.print_template_override import PrintTemplateOverride  # noqa: E402
from app.models.region import Region  # noqa: E402

checks: list[dict] = []
notes: list[str] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    checks.append({"name": name, "ok": bool(ok), "detail": str(detail)})


def write_result(exit_code: int) -> None:
    payload = {
        "testDatabase": TEST_DB,
        "actualDatabaseInUse": settings.database_name,
        "passed": sum(1 for item in checks if item["ok"]),
        "failed": sum(1 for item in checks if not item["ok"]),
        "checks": checks,
        "notes": notes,
    }
    RESULT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if settings.database_name != TEST_DB:
    check("临时库已生效（settings.database_name）", False, f"{settings.database_name} != {TEST_DB}")
    write_result(2)
    raise SystemExit(2)

from fastapi import HTTPException  # noqa: E402

from app.services import print_template_resolver as resolver  # noqa: E402
from app.services.contract_template_admin_service import (  # noqa: E402
    contract_template_admin_service as admin,
)
from app.services.contract_template_service import (  # noqa: E402
    contract_template_service as svc,
)

# ==== A. 建表 ================================================================
bootstrap_database()

COUNTY_MARKER = "<!-- OVERRIDE:COUNTY-150526 -->"
TOWN_MARKER = "<!-- OVERRIDE:TOWN-150526101 -->"

with SessionLocal() as db:
    county = db.scalar(
        select(Region).where(Region.level == "county").order_by(Region.code).limit(1)
    )
    if county is None:
        check("夹具：种子里存在县级区域", False, "regions 表无 level=county 行")
        write_result(3)
        raise SystemExit(3)
    county_code = county.code
    town_code = f"{county_code}101"
    # 全国种子只到县级（镇不入种子），镇行由业务导入补齐 —— 这里手工插夹具镇。
    county_full = county.full_name or county.name
    town = Region(
        name="夹具镇", code=town_code, level="town", parent_id=county.id,
        full_name=f"{county_full}/夹具镇",
        qs_full_name=f"{county.qs_full_name or county_full}/夹具镇",
    )
    db.add(town)
    db.commit()

    group14 = f"{town_code}001001"          # 组级 14 位业务码（村/组行不存在）
    village12 = f"{town_code}001"           # 村级 12 位（村行不存在）
    ghost_code = "999999999"                # regions 表里不存在的幽灵码

    check("A1 建表：print_template_overrides 已随 bootstrap 建出", True, "")

    # 唯一约束
    db.add(PrintTemplateOverride(region_code=county_code, template_key="contract", content="x"))
    db.commit()
    db.add(PrintTemplateOverride(region_code=county_code, template_key="contract", content="y"))
    try:
        db.commit()
        check("A2 唯一约束：(region_code, template_key) 不可重复", False, "重复插入未报错")
    except Exception as exc:
        db.rollback()
        check("A2 唯一约束：(region_code, template_key) 不可重复", True, type(exc).__name__)

    # ==== B. 解析优先级 =====================================================
    resolved = resolver.resolve_print_template(db, "contract", ghost_code)
    check(
        "B1 幽灵码（regions 不存在）→ 默认母版",
        resolved["hit"] == "default" and resolved["regionCode"] is None
        and COUNTY_MARKER not in resolved["source"],
        f"hit={resolved['hit']}",
    )

    # 保存县级变体（内容 = 默认母版 + 标记，保证仍是合法 Jinja）
    default_source = resolver.resolve_print_template(db, "contract", None)["source"]
    admin.save_print_template_override(
        db, "contract", county_code, default_source + "\n" + COUNTY_MARKER,
        updated_by="verify",
    )
    resolved = resolver.resolve_print_template(db, "contract", group14)
    check(
        "B2 组级业务码解析 → 命中县级变体",
        resolved["hit"] == "county" and resolved["regionCode"] == county_code
        and COUNTY_MARKER in resolved["source"],
        f"hit={resolved['hit']} region={resolved['regionCode']}",
    )

    # 保存镇级变体 → 优先级高于县
    admin.save_print_template_override(
        db, "contract", town_code, default_source + "\n" + TOWN_MARKER,
        updated_by="verify",
    )
    resolved = resolver.resolve_print_template(db, "contract", group14)
    check(
        "B3 镇级变体优先于县级",
        resolved["hit"] == "town" and resolved["regionCode"] == town_code
        and TOWN_MARKER in resolved["source"],
        f"hit={resolved['hit']} region={resolved['regionCode']}",
    )

    # 村级 12 位码（村行不存在）→ 候选切前 9 位命中镇
    resolved = resolver.resolve_print_template(db, "contract", village12)
    check(
        "B4 村级码（村行不存在）→ 切前缀命中镇级",
        resolved["hit"] == "town" and resolved["regionCode"] == town_code,
        f"hit={resolved['hit']} region={resolved['regionCode']}",
    )

    # 6 位码以下/空码 → 默认
    resolved = resolver.resolve_print_template(db, "contract", "")
    check("B5 空区域码 → 默认母版", resolved["hit"] == "default", "")

    # get_print_template 带 hit 信息
    read = admin.get_print_template("contract", db=db, region_code=group14)
    check(
        "B6 get_print_template 返回命中信息",
        read["hit"] == "town" and read["hitRegionCode"] == town_code
        and read["hitRegionName"] == "夹具镇",
        f"hit={read['hit']} name={read['hitRegionName']}",
    )

    # ==== C. CRUD 校验 ======================================================
    def expect_422(name: str, fn) -> None:
        try:
            fn()
            check(name, False, "未抛 422")
        except HTTPException as exc:
            check(name, exc.status_code == 422, f"status={exc.status_code} detail={exc.detail}")

    expect_422(
        "C1 保存：区域不存在拒绝",
        lambda: admin.save_print_template_override(db, "contract", ghost_code, "x"),
    )
    expect_422(
        "C2 保存：Jinja 语法错误拒绝",
        lambda: admin.save_print_template_override(
            db, "contract", county_code, "{% for %}",
        ),
    )
    expect_422(
        "C3 保存：漏变量（未定义属性取值）试渲染拦截",
        lambda: admin.save_print_template_override(
            db, "contract", county_code, default_source + "\n{{ missing.sub }}",
        ),
    )

    # 村级行（12 位）不允许挂变体
    village_row = Region(
        name="夹具村", code=village12, level="village", parent_id=town.id,
        full_name=f"{county_full}/夹具镇/夹具村",
        qs_full_name=f"{county.qs_full_name or county_full}/夹具镇/夹具村",
    )
    db.add(village_row)
    db.commit()
    expect_422(
        "C4 保存：村级及以下不允许定制",
        lambda: admin.save_print_template_override(db, "contract", village12, "x"),
    )

    # 调查表三兄弟（带 flags 切页的条目）禁止存区域变体：业务打印按全册条目
    # （cadastral-survey）解析变体，单表条目的变体是死变体。
    expect_422(
        "C4b 保存：共用母版单表条目（issuer-survey）拒绝定制",
        lambda: admin.save_print_template_override(db, "issuer-survey", county_code, "x"),
    )

    # 合法覆盖保存（upsert 同键不重复插行）
    admin.save_print_template_override(
        db, "contract", county_code, default_source + "\n" + COUNTY_MARKER + " v2",
    )
    cnt = db.scalar(
        select(func.count()).select_from(PrintTemplateOverride).where(
            PrintTemplateOverride.template_key == "contract",
            PrintTemplateOverride.region_code == county_code,
        )
    )
    check("C5 保存：同键覆盖为 upsert（不重复插行）", cnt == 1, f"rows={cnt}")

    items = admin.list_print_template_overrides(db)
    contract_items = [i for i in items if i["key"] == "contract"]
    check(
        "C6 变体清单：条目带区域码/名称/层级",
        len(contract_items) == 2
        and {i["regionCode"] for i in contract_items} == {county_code, town_code}
        and {i["level"] for i in contract_items} == {"county", "town"},
        json.dumps(contract_items, ensure_ascii=False),
    )

    # ==== D. 业务渲染接线 ===================================================
    # 文件名 → key 映射覆盖所有业务渲染入口
    expected_map = {
        "contract.html": "contract",
        "poltsketchmap.html": "plot-sketch-map",
        "registration_application.html": "registration-application",
        "collective_registration_application.html": "collective-registration-application",
        "household_registration_application.html": "household-registration-application",
        "land_change_sheet.html": "land-change-sheet",
        "member_change_sheet.html": "member-change-sheet",
        "cadastral_survey.html": "cadastral-survey",  # 三兄弟共用母版，取无 flags 的全册 key
    }
    for filename, key in expected_map.items():
        got = resolver.template_key_for_filename(filename)
        check(f"D1 文件名映射 {filename} → {key}", got == key, f"got={got}")

    # _template_for：变体对 contract.html 生效（此刻镇级变体还在 → 命中镇级标记）
    tmpl = svc._template_for(db, filename="contract.html", region_code=group14)
    rendered = tmpl.render(**admin._sample_context())
    check(
        "D3 渲染结果携带变体标记（镇级优先）",
        TOWN_MARKER in rendered and COUNTY_MARKER not in rendered,
        "",
    )
    # 6 位县级码 → 命中县级变体（含 C5 覆盖保存的 v2）
    tmpl_county = svc._template_for(db, filename="contract.html", region_code=county_code)
    rendered_county = tmpl_county.render(**admin._sample_context())
    check(
        "D3b 县级码渲染命中县级变体（v2 覆盖生效）",
        COUNTY_MARKER in rendered_county and "v2" in rendered_county
        and TOWN_MARKER not in rendered_county,
        "",
    )
    # 无 db / 无区域码 → 回落默认文件
    tmpl_default = svc._template_for(None, filename="contract.html", region_code=None)
    rendered_default = tmpl_default.render(**admin._sample_context())
    check(
        "D4 无区域码 → 默认母版（不带变体标记）",
        COUNTY_MARKER not in rendered_default,
        "",
    )

    # 空白 Word 带区域解析（应使用镇级变体且能正常出 docx）
    blank = admin.render_blank_word("contract", db=db, region_code=group14)
    check(
        "D5 空白 Word 按区域变体渲染出 docx",
        isinstance(blank, bytes) and blank[:2] == b"PK",
        f"bytes={len(blank)}",
    )

    # 变体清单计数进入母版清单
    lst = admin.list_print_templates(db)
    contract_item = next(i for i in lst if i["key"] == "contract")
    check(
        "D6 母版清单带 overrideCount",
        contract_item["overrideCount"] == 2,
        f"count={contract_item['overrideCount']}",
    )

    # ==== E. 删除回落 + seed 幂等 ===========================================
    admin.delete_print_template_override(db, "contract", town_code)
    resolved = resolver.resolve_print_template(db, "contract", group14)
    check(
        "E1 删除镇级变体 → 回落县级",
        resolved["hit"] == "county" and resolved["regionCode"] == county_code,
        f"hit={resolved['hit']}",
    )
    try:
        admin.delete_print_template_override(db, "contract", town_code)
        check("E2 删除不存在的变体 → 404", False, "未抛 404")
    except HTTPException as exc:
        check("E2 删除不存在的变体 → 404", exc.status_code == 404, f"status={exc.status_code}")

    before = db.scalar(select(func.count()).select_from(PrintTemplateOverride))
    bootstrap_database()
    after = db.scalar(select(func.count()).select_from(PrintTemplateOverride))
    check(
        "E3 重跑 bootstrap（seed 幂等）不冲掉变体",
        before == after and after >= 1,
        f"before={before} after={after}",
    )

    # 清掉县级变体后回落默认
    admin.delete_print_template_override(db, "contract", county_code)
    resolved = resolver.resolve_print_template(db, "contract", group14)
    check(
        "E4 全部删除 → 默认母版",
        resolved["hit"] == "default" and COUNTY_MARKER not in resolved["source"],
        f"hit={resolved['hit']}",
    )

failed = sum(1 for item in checks if not item["ok"])
write_result(0 if failed == 0 else 2)
raise SystemExit(0 if failed == 0 else 2)
