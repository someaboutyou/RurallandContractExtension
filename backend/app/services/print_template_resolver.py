"""打印模板区域变体解析（2026-12-02 模板多元化）。

解析链（用户定案口径）：**镇行政区代码 + name → 县行政区代码 + name → 默认母版**。

- ``name`` 即 ``contract_template_admin_service.template_registry`` 的模板 key
  （如 ``contract`` / ``cadastral-survey``）；
- 默认母版在 ``app/templates/*.html``（随包分发）；变体存
  ``print_template_overrides`` 表（升级不覆盖）；
- 区域候选从业务码（fbfbm/cbfbm 14 位、批次 region_code）**前缀切片**得到，
  但只保留 ``regions`` 表真实存在的节点 —— 源确权数据存在非标村码
  （巨日合村委会 227 vs 国标 200，2026-10-22），裸切前缀可能切出幽灵码；
- 本模块被 ``contract_template_service``（业务渲染）与
  ``contract_template_admin_service``（管理页/空白 Word）共同使用，
  对 admin service 的引用一律**函数内延迟导入**，避免循环依赖
  （admin service 顶层 import 了 contract_template_service）。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.print_template_override import PrintTemplateOverride
from app.models.region import Region

HIT_DEFAULT = "default"
HIT_TOWN = "town"
HIT_COUNTY = "county"


def resolve_override_region_candidates(
    db: Session, region_code: str | None
) -> list[tuple[str, str]]:
    """业务码 → 变体解析候选 ``[(区域码, 层级)]``，**镇在前、县在后**。

    - ``region_code`` 可为 fbfbm / cbfbm（14 位组级码）或批次 region_code
      （可能是村 12 位 / 组 14 位）：镇 = 前 9 位、县 = 前 6 位；
    - 候选必须能在 ``regions`` 表查到才算数（防非标码切出幽灵节点）；
    - 县码带 ``rstrip("0")`` 回落（与 ``_resolve_region_chain`` 同口径，
      兼容市辖区类 6 位码），仅在精确 6 位码查不到时启用。
    """
    code = str(region_code or "").strip()
    if len(code) < 6:
        return []

    wanted: list[str] = []
    if len(code) >= 9:
        wanted.append(code[:9])
    wanted.append(code[:6])

    rows = db.execute(
        select(Region.code, Region.level)
        .where(Region.code.in_(wanted))
        .execution_options(skip_tenant_scope=True)
    ).all()
    found = {row.code: row.level for row in rows}

    candidates: list[tuple[str, str]] = []
    if len(code) >= 9 and code[:9] in found:
        candidates.append((code[:9], HIT_TOWN))
    if code[:6] in found:
        candidates.append((code[:6], HIT_COUNTY))
    else:
        county_fallback = code[:6].rstrip("0")
        if county_fallback and county_fallback in found:
            candidates.append((county_fallback, HIT_COUNTY))
    return candidates


def resolve_print_template(
    db: Session, template_key: str, region_code: str | None
) -> dict:
    """按「镇 → 县 → 默认」解析模板源文本。

    返回 ``{"source": 模板源文本, "hit": default|town|county,
    "regionCode": 命中的区域码或 None}``。key 不在 registry 时抛 KeyError
    （调用方先自行校验 key 合法性）。
    """
    from app.services.contract_template_admin_service import (
        contract_template_admin_service,
    )

    # 先校验 key 合法（未注册的 key 一律 404，避免拿任意字符串查表）。
    contract_template_admin_service._resolve_template_meta(template_key)

    for code, level in resolve_override_region_candidates(db, region_code):
        row = db.scalar(
            select(PrintTemplateOverride).where(
                PrintTemplateOverride.region_code == code,
                PrintTemplateOverride.template_key == template_key,
            )
        )
        if row is not None:
            return {"source": row.content, "hit": level, "regionCode": code}

    meta, path = contract_template_admin_service._resolve_print_template_path(
        template_key
    )
    return {
        "source": path.read_text(encoding="utf-8"),
        "hit": HIT_DEFAULT,
        "regionCode": None,
        "_meta": meta,
    }


def template_key_for_filename(filename: str) -> str | None:
    """母版文件名 → registry key（业务渲染层只知道文件名）。

    多个 key 共用同一文件时（调查表三兄弟共用 ``cadastral_survey.html``），
    取**不带 flags 切页**的那条（业务渲染渲染的是全册/带 include flags 的
    完整上下文，与 ``cadastral-survey`` 条目对应）。
    """
    from app.services.contract_template_admin_service import (
        contract_template_admin_service,
    )

    registry = contract_template_admin_service.template_registry
    fallback = None
    for key, meta in registry.items():
        if meta.get("filename") != filename:
            continue
        if not meta.get("flags"):
            return key
        fallback = fallback or key
    return fallback
