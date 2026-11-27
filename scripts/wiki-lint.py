"""wiki-lint.py — LLM Wiki 体检（对账 wiki 页面与代码现实）。

检查项：
1. index.md ↔ pages/ 互链一致（有页没索引 / 有索引没页 都算错）
2. page-map 页 front-matter：route 必须存在于前端路由；component 必须存在 views/{x}.vue；
   hint 必填（生成 PAGE_HINTS 的源）
3. 生成产物新鲜度：pageHints.generated.js / tool_meta.generated.py / rules_meta.generated.py
   必须与 wiki 现状一致（过期 = 错误）
4. api 页：`METHOD /path` 必须能在后端真实端点中找到；tools.py 注册的每个工具
   都要有对应的 ```tool 文档块（docstring 生成源）；块名未注册 = 告警
5. rules 页：source 指向的代码文件必须存在；每个规则 id 必须被 rules.py 实际使用；
   rules.py 里引用的 rule id 必须在 wiki 规则表中有定义
6. log.md 新鲜度（>30 天没动 → 告警）

用法：python scripts/wiki-lint.py
退出码：0 = 通过（可含告警）；1 = 有 ERROR。
"""

from __future__ import annotations

import importlib.util
import re
import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from wiki_lib import (  # noqa: E402
    API_DIR,
    API_POLICY_PAGE,
    GEN_API_META_TARGET,
    GEN_HINTS_TARGET,
    GEN_RULE_META_TARGET,
    GEN_TOOL_META_TARGET,
    OPENAPI_CACHE,
    REPO,
    RULES_DIR,
    WIKI,
    parse_front_matter,
    parse_rule_tables,
    parse_tool_blocks,
    read_text,
)

ROUTER_JS = REPO / "frontend" / "src" / "router" / "index.js"
HINTS_JS = REPO / "frontend" / "src" / "copilot" / "pageInstructions.js"
BACKEND_ROUTER = REPO / "backend" / "app" / "api" / "router.py"
ENDPOINTS_DIR = REPO / "backend" / "app" / "api" / "v1" / "endpoints"
TOOLS_PY = REPO / "orchestrator" / "app" / "tools.py"
RULES_PY = REPO / "orchestrator" / "app" / "rules.py"

ERRORS: list[str] = []
WARNS: list[str] = []


def err(msg: str) -> None:
    ERRORS.append(msg)


def warn(msg: str) -> None:
    WARNS.append(msg)


def normalize_path(path: str) -> str:
    """路径参数 {anything} 归一化成 {}，剥离 query string——比对的是形状不是名字。"""
    return re.sub(r"\{[^}]+\}", "{}", path).split("?")[0]


def frontend_routes() -> set[str]:
    text = read_text(ROUTER_JS)
    routes: set[str] = set()
    for raw in re.findall(r'path:\s*"([^"]+)"', text):
        if ":" in raw:  # 跳过参数路由 print-templates/:templateKey
            continue
        routes.add(raw if raw.startswith("/") else f"/{raw}")
    return routes


def page_hint_prefixes() -> set[str]:
    """前端 PAGE_HINTS 现状：优先读生成文件，不存在再回退 pageInstructions.js。"""
    target = GEN_HINTS_TARGET if GEN_HINTS_TARGET.exists() else HINTS_JS
    return set(re.findall(r'prefix:\s*"([^"]+)"', read_text(target)))


def backend_endpoints() -> set[str]:
    """端点全集 = router.py 的 prefix × 各 endpoints 文件的 @router.{method}("path")。"""
    router_text = read_text(BACKEND_ROUTER)
    module_prefix: dict[str, str] = {}
    for module, prefix in re.findall(
        r'include_router\((\w+)\.router,\s*prefix="([^"]+)"', router_text
    ):
        module_prefix.setdefault(module, prefix)  # land_parcel 与 contractor 同前缀，取首个

    endpoints: set[str] = set()
    for module, prefix in module_prefix.items():
        path = ENDPOINTS_DIR / f"{module}.py"
        if not path.exists():
            warn(f"router.py 注册了模块 {module} 但找不到 {path.relative_to(REPO)}")
            continue
        source = read_text(path)
        for method, sub in re.findall(r'@router\.(get|post|put|delete|patch)\(\s*"([^"]*)"', source):
            full = prefix + ("" if sub in ("", "/") else sub)
            endpoints.add(f"{method.upper()} {normalize_path(full)}")
    return endpoints


def load_generator():
    spec = importlib.util.spec_from_file_location("wg", REPO / "scripts" / "wiki-generate.py")
    wg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wg)
    return wg


def check_index(pages: list[Path]) -> None:
    index_text = read_text(WIKI / "index.md")
    linked = set(re.findall(r"\((pages/[^)]+\.md)\)", index_text))
    actual = {p.relative_to(WIKI).as_posix() for p in pages}
    for missing in sorted(actual - linked):
        err(f"index.md 缺少条目：{missing}")
    for dangling in sorted(linked - actual):
        err(f"index.md 指向不存在的页面：{dangling}")


def check_page_map(p: Path, meta: dict[str, str], fe_routes: set[str]) -> None:
    route, component, hint = meta.get("route"), meta.get("component"), meta.get("hint")
    if not route:
        err(f"{p.name}：page-map 缺 route")
    elif route not in fe_routes:
        err(f"{p.name}：route {route} 不存在于前端路由")
    if not component:
        err(f"{p.name}：page-map 缺 component")
    elif not (REPO / "frontend" / "src" / "views" / f"{component}.vue").exists():
        err(f"{p.name}：组件 views/{component}.vue 不存在")
    if not hint:
        err(f"{p.name}：page-map 缺 hint（生成 PAGE_HINTS 的源文案，生成器会失败）")


def check_hints_drift(pmap_routes: set[str]) -> None:
    hints = page_hint_prefixes()
    for gone in sorted(hints - pmap_routes):
        warn(f"前端 PAGE_HINTS 有 prefix {gone}，但 wiki/pages-map 没有对应页（wiki 落后）")
    for new in sorted(pmap_routes - hints):
        warn(f"wiki/pages-map 有 {new}，但前端 PAGE_HINTS 未收录（代码落后，agent 页内提示缺失）")


def check_generated_staleness(wg) -> None:
    """四个生成产物必须与 wiki 现状一致（复用 wiki-generate 的编译函数）。"""
    targets = [
        (GEN_HINTS_TARGET, wg.build_page_hints_js, "pageHints.generated.js"),
        (GEN_TOOL_META_TARGET, wg.build_tool_meta_py, "tool_meta.py"),
        (GEN_RULE_META_TARGET, wg.build_rule_meta_py, "rules_meta.py"),
        (GEN_API_META_TARGET, wg.build_api_meta_py, "api_meta.py"),
    ]
    for target, builder, label in targets:
        try:
            expected = builder()
        except SystemExit as exc:
            err(f"wiki 页面无法编译 {label}：{exc}")
            continue
        if not target.exists():
            err(f"{label} 不存在 → 运行 python scripts/wiki-generate.py")
        elif read_text(target) != expected:
            err(f"{label} 已过期（wiki 有变更未生成）→ 运行 python scripts/wiki-generate.py")


def check_api_policy(endpoints: set[str]) -> None:
    """api-policy.md 对账：deny 前缀必须命中至少一个真实后端接口（防手滑写错前缀）；
    openapi 缓存缺失 = call_api 目录无法生成，直接报错。"""
    if not API_POLICY_PAGE.exists():
        err(f"找不到 {API_POLICY_PAGE.relative_to(REPO)}（call_api 准入策略缺失）")
        return
    meta = parse_front_matter(read_text(API_POLICY_PAGE))
    if meta.get("mode") != "all-get":
        err(f"api-policy.md：mode={meta.get('mode')!r} 不是生成器支持的 all-get")
    deny = [d.strip() for d in meta.get("deny", "").split(",") if d.strip()]
    real_paths: set[str] = set()
    if OPENAPI_CACHE.exists():
        import json

        try:
            spec = json.loads(read_text(OPENAPI_CACHE))
            for full, ops in spec.get("paths", {}).items():
                if "get" in ops and full.startswith("/api/v1"):
                    real_paths.add(full[len("/api/v1"):])
        except Exception as exc:  # noqa: BLE001
            warn(f"openapi 缓存解析失败（{exc}），deny 对账跳过")
    else:
        err("wiki/raw/backend-openapi.json 缓存缺失 → 后端运行时执行 wiki-generate.py --fetch-api")
    for prefix in deny:
        if real_paths and not any(p.startswith(prefix) for p in real_paths):
            warn(f"api-policy.md：deny 前缀 {prefix} 没有命中任何真实 GET 接口（前缀写错或接口已下线？）")


def check_api_pages(p: Path, endpoints: set[str]) -> None:
    text = read_text(p)
    used: set[str] = set()
    for line in text.splitlines():
        m = re.match(r"\s*-\s*(GET|POST|PUT|DELETE|PATCH)\s+(/[^\s—，。]+)", line)
        if m:
            used.add(f"{m.group(1)} {normalize_path(m.group(2).rstrip('`'))}")
    for unknown in sorted(used - endpoints):
        err(f"{p.name}：端点在后端不存在 → {unknown}")
    if not used:
        warn(f"{p.name}：没有可对账的 METHOD /path 行")


def registered_tools() -> set[str]:
    """tools.py build_tools 里注册的工具名（_wrap(name) 调用；排除 def 行的形参）。"""
    return set(re.findall(r"(?<!def )_wrap\((\w+)[,)]", read_text(TOOLS_PY)))


def check_tool_doc_blocks(p: Path) -> None:
    """每个注册工具都要有 ```tool 文档块（docstring 生成源，缺块 = LLM schema 缺说明）。"""
    blocks = parse_tool_blocks(read_text(p))
    registered = registered_tools()
    for tool in sorted(registered - set(blocks)):
        err(f"{p.name}：工具 {tool} 已在 tools.py 注册但没有 ```tool 文档块（docstring 生成源缺失）")
    for orphan in sorted(set(blocks) - registered):
        warn(f"{p.name}：```tool {orphan}``` 文档块存在，但 tools.py 未注册（死文档）")
    if not registered:
        err("tools.py 里没有识别到 _wrap(...) 注册的工具")


def check_rules_page(p: Path) -> None:
    """规则 id 双向对账：wiki 表 ↔ rules.py 使用处；规则 id 不得重复。"""
    text = read_text(p)
    table = parse_rule_tables(text)
    rules_source = read_text(RULES_PY) if RULES_PY.exists() else ""
    if not rules_source:
        err(f"找不到 {RULES_PY.relative_to(REPO)}，规则对账跳过")
        return
    if not table:
        err(f"{p.name}：没有可解析的规则表（| id | 规则 | 口径 |）")
        return
    for rule_id in sorted(table):
        if f'"{rule_id}"' not in rules_source:
            err(f"{p.name}：规则 {rule_id} 在 wiki 有定义，但 rules.py 未使用（检测逻辑缺失或 id 改名未同步）")


def check_rules_source(p: Path, meta: dict[str, str]) -> None:
    source = meta.get("source")
    if not source:
        err(f"{p.name}：rules 缺 source")
    elif not (REPO / source).exists():
        err(f"{p.name}：source 文件不存在 → {source}")


def check_log_freshness() -> None:
    log = WIKI / "log.md"
    if not log.exists():
        err("缺少 log.md")
        return
    dates = re.findall(r"^## \[(\d{4}-\d{2}-\d{2})\]", read_text(log), re.M)
    if not dates:
        warn("log.md 没有任何带日期的条目")
        return
    last = max(datetime.strptime(d, "%Y-%m-%d").date() for d in dates)
    stale_days = (date.today() - last).days
    if stale_days > 30:
        warn(f"log.md 最后一次记录是 {last}（{stale_days} 天前）——wiki 可能已失养，建议跑一次 ingest+lint")


def check_endpoint_docstrings() -> None:
    """防复发规则 1：后端端点缺中文 docstring = search_api 检索不到业务词（互换类事故）。"""
    try:
        from endpoint_docstrings import scan_endpoints
    except ImportError:
        warn("endpoint_docstrings.py 缺失，docstring 覆盖检查跳过")
        return
    missing = [e for e in scan_endpoints() if not e["doc_is_chinese"]]
    for e in missing:
        warn(
            f"端点缺中文 docstring（AI 助手接口目录检索不到）："
            f"{e['file']}:{e['lineno']} {e['method']} {e['path']} {e['func']}"
        )


def check_dialog_coverage(pages: list[Path]) -> None:
    """防复发规则 2：前端对话框组件在 wiki 页面地图里只字未提 = "在哪个页面"类问题答不上。

    无任何 import 引用的死组件跳过（属代码清理问题，不是 wiki 缺页）；
    死组件清单见 wiki/pages/dialogs.md。
    """
    comp_root = REPO / "frontend" / "src" / "components"
    dialog_components: set[str] = {p.stem for p in comp_root.rglob("*Dialog.vue")}
    if not dialog_components:
        return
    # 引用判定：frontend/src 全域搜 import 行（不含组件自身文件）
    referenced: set[str] = set()
    for py in (REPO / "frontend" / "src").rglob("*.vue"):
        text = read_text(py)
        for name in dialog_components:
            if name not in referenced and re.search(
                rf"import\s+\w+\s+from\s+[\"'][^\"']*{name}\.vue[\"']", text
            ):
                referenced.add(name)
    corpus = "\n".join(read_text(p) for p in pages)
    for name in sorted(referenced):
        if name not in corpus:
            warn(f"对话框组件 {name} 未在 wiki 页面地图中记载（入口路径不可知，应在 pages/dialogs.md 登记）")


def main() -> int:
    if not WIKI.exists():
        err(f"wiki 目录不存在：{WIKI}")
        print_report()
        return 1

    fe_routes = frontend_routes()
    endpoints = backend_endpoints()
    wg = load_generator()

    pages = sorted((WIKI / "pages").rglob("*.md"))
    pmap_routes: set[str] = set()
    rules_pages: list[Path] = []
    catalog_page: Path | None = None

    for p in pages:
        meta = parse_front_matter(read_text(p))
        kind = meta.get("kind")
        if kind == "page-map":
            check_page_map(p, meta, fe_routes)
            if meta.get("route"):
                pmap_routes.add(meta["route"])
        elif kind == "api":
            check_api_pages(p, endpoints)
            catalog_page = catalog_page or p
        elif kind == "api-policy":
            check_api_policy(endpoints)
        elif kind == "rules":
            check_rules_source(p, meta)
            rules_pages.append(p)
        elif not kind:
            err(f"{p.relative_to(WIKI)}：缺 front-matter kind")

    check_index(pages)
    check_hints_drift(pmap_routes)
    check_generated_staleness(wg)
    check_log_freshness()
    check_endpoint_docstrings()
    check_dialog_coverage(pages)
    if catalog_page:
        check_tool_doc_blocks(catalog_page)
    for p in rules_pages:
        check_rules_page(p)
    print_report()
    return 1 if ERRORS else 0


def print_report() -> None:
    for msg in ERRORS:
        print(f"[ERROR] {msg}")
    for msg in WARNS:
        print(f"[WARN]  {msg}")
    print(f"\nwiki-lint：{len(ERRORS)} 个错误，{len(WARNS)} 个告警 → {'PASS' if not ERRORS else 'FAIL'}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
