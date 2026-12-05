"""导入进度提示的中文显示层。

进度上报里的 ``currentLayer`` 保留技术名（mdb 表名 / shp 文件名 /
boundary-* 阶段键 / GDB 图层名），便于日志与排查对账；前端展示的
``message`` 由这里翻译成业务可读的中文，例如：

- ``[XX村] FBF``          → ``[XX村] 正在导入发包方（FBF）``
- ``DK1505262019``        → ``正在导入承包地块（DK）``
- ``boundary-lines 3``    → ``正在生成界址线（由相邻界址点连线，第 3 批）``
- ``boundary-points done``→ ``界址点生成完成``

翻译不出的名字原样回退为 ``正在导入 <原名>``，保证任何图层都有提示。
"""

from __future__ import annotations

import re

# 形如 "[单元名] 技术名" 的前缀（多 mdb 包逐单元导入时由 gb_package 拼上）
_UNIT_PREFIX_RE = re.compile(r"^\[(?P<unit>.+?)\]\s*(?P<body>.+)$")

# shp 文件名形如 DK1505262019.shp，按字母前缀识别图层类型
_LAYER_PREFIX_RE = re.compile(r"^[A-Za-z_]+")

#: 图层/表技术名 → 中文显示名（键一律小写；含文件名字母前缀）
LAYER_DISPLAY_NAMES: dict[str, str] = {
    # 权属 mdb 表（NY/T 2539）
    "fbf": "发包方（FBF）",
    "cbf": "承包方（CBF）",
    "cbf_jtcy": "承包方家庭成员（CBF_JTCY）",
    "cbht": "承包合同（CBHT）",
    "cbdkxx": "承包地块信息（CBDKXX）",
    "lzht": "流转合同（LZHT）",
    "cbjyqzdjb": "承包经营权登记簿（CBJYQZDJB）",
    "cbjyqz": "承包经营权证（CBJYQZ）",
    "qslyzlfj": "权属流转附件（QSLYZLFJ）",
    "cbjyqz_qzbf": "经营权证补发（CBJYQZ_QZBF）",
    "cbjyqz_qzhf": "经营权证换发（CBJYQZ_QZHF）",
    "cbjyqz_qzzx": "经营权证注销（CBJYQZ_QZZX）",
    # 空间层（shp / GDB 图层，含文件名字母前缀：dk → DK1505262019）
    "dk": "承包地块（DK）",
    "jzd": "界址点（JZD）",
    "jzx": "界址线（JZX）",
    "kzd": "控制点（KZD）",
    "xjxzq": "乡级行政区（XJXZQ）",
    "xjqy": "乡级区域（XJQY）",
    "cjqy": "村级区域（CJQY）",
    "zjqy": "组级区域（ZJQY）",
    "qyjx": "区域界线（QYJX）",
    "dzdw": "点状地物（DZDW）",
    "xzdw": "线状地物（XZDW）",
    "mzdw": "面状地物（MZDW）",
    "zj": "注记（ZJ）",
    "jbntbhq": "基本农田保护区（JBNTBHQ）",
}

#: 国标包界址推导阶段键（gb_package.derive_and_enrich_boundaries）→ 动作文案
BOUNDARY_STEP_NAMES: dict[str, str] = {
    "boundary-scan": "扫描地块图形、提取界址点坐标",
    "boundary-points": "生成界址点（由地块图形推导）",
    "boundary-edges": "分析地块边界、收集界址线点对",
    "boundary-lines": "生成界址线（由相邻界址点连线）",
}

#: 阶段完成文案（进度提示 ``<step> done`` 时使用）
BOUNDARY_DONE_NAMES: dict[str, str] = {
    "boundary-scan": "地块图形扫描完成",
    "boundary-points": "界址点生成完成",
    "boundary-edges": "界址线点对收集完成",
    "boundary-lines": "界址线生成完成，开始回填点/线属性",
}


def _display_name(body: str) -> str | None:
    """技术名 → 中文显示名：先整名精确匹配，再按字母前缀匹配（DK1505262019）。"""
    name = LAYER_DISPLAY_NAMES.get(body.lower())
    if name:
        return name
    prefix_match = _LAYER_PREFIX_RE.match(body)
    if prefix_match:
        return LAYER_DISPLAY_NAMES.get(prefix_match.group(0).lower())
    return None


def layer_progress_message(label: str | None) -> str:
    """进度上报的技术标签 → 前端展示用中文提示；翻译不出时原样回退。"""
    if not label:
        return ""
    unit_prefix, body = "", label
    unit_match = _UNIT_PREFIX_RE.match(label)
    if unit_match:
        unit_prefix = f"[{unit_match.group('unit')}] "
        body = unit_match.group("body")

    parts = body.split()
    step_key = parts[0].lower() if parts else ""
    if step_key in BOUNDARY_STEP_NAMES:
        if len(parts) > 1 and parts[1].lower() == "done":
            return f"{unit_prefix}{BOUNDARY_DONE_NAMES.get(step_key, body)}"
        if len(parts) > 1 and parts[1].isdigit():
            return f"{unit_prefix}正在{BOUNDARY_STEP_NAMES[step_key]}，第 {parts[1]} 批"
        return f"{unit_prefix}正在{BOUNDARY_STEP_NAMES[step_key]}"

    name = _display_name(body)
    if name:
        return f"{unit_prefix}正在导入{name}"
    return f"{unit_prefix}正在导入 {body}"
