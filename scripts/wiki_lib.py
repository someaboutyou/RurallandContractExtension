"""wiki_lib.py — wiki 工具脚本（lint / generate）共享的小工具函数。"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WIKI = REPO / "wiki"
PAGE_MAP_DIR = WIKI / "pages" / "pages-map"
API_DIR = WIKI / "pages" / "api"
RULES_DIR = WIKI / "pages" / "rules"
API_POLICY_PAGE = API_DIR / "api-policy.md"
OPENAPI_CACHE = WIKI / "raw" / "backend-openapi.json"
OPENAPI_URL = "http://127.0.0.1:8000/openapi.json"
GEN_HINTS_TARGET = REPO / "frontend" / "src" / "copilot" / "pageHints.generated.js"
GEN_TOOL_META_TARGET = REPO / "orchestrator" / "app" / "tool_meta.py"
GEN_RULE_META_TARGET = REPO / "orchestrator" / "app" / "rules_meta.py"
GEN_API_META_TARGET = REPO / "orchestrator" / "app" / "api_meta.py"


def read_text(path: Path) -> str:
    # 源码多 BOM，统一 utf-8-sig
    return path.read_text(encoding="utf-8-sig")


def parse_front_matter(text: str) -> dict[str, str]:
    """解析页首 `---\\nkey: value\\n---` front-matter（单行标量）。

    值两端成对的双引号会被剥掉（作者可自由加引号）；值内部允许含冒号。
    """
    meta: dict[str, str] = {}
    if not text.startswith("---"):
        return meta
    end = text.find("\n---", 3)
    if end < 0:
        return meta
    for line in text[4:end].splitlines():
        if ":" in line and not line.startswith("#"):
            key, _, value = line.partition(":")
            value = value.strip()
            if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
                value = value[1:-1]
            meta[key.strip()] = value
    return meta


def parse_tool_blocks(catalog_text: str) -> dict[str, str]:
    """从 API 目录页提取 ```tool <name> 文档块 → {工具名: docstring 全文}。"""
    blocks: dict[str, str] = {}
    for m in re.finditer(r"^```tool\s+(\w+)\s*\n(.*?)^```", catalog_text, re.M | re.S):
        blocks[m.group(1)] = m.group(2).strip("\n")
    return blocks


def parse_rule_tables(rules_text: str) -> dict[str, dict[str, str]]:
    """从业务规则页提取规则表（| id | 规则 | 口径 |）→ {id: {title, criteria}}。

    severity 由所在章节标题推断：含「warning」的章节 → warning，否则 error。
    """
    result: dict[str, dict[str, str]] = {}
    section = ""
    for line in rules_text.splitlines():
        heading = re.match(r"^#{2,3}\s+(.*)", line)
        if heading:
            section = heading.group(1)
            continue
        m = re.match(r"^\|\s*([a-z][a-z0-9_]*)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|$", line)
        if m and m.group(1) not in ("id",):
            severity = "warning" if "warning" in section.lower() or "warning" in section else "error"
            result[m.group(1)] = {"title": m.group(2), "criteria": m.group(3), "severity": severity}
    return result
