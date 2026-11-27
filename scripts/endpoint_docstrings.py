"""endpoint_docstrings.py — 用 AST 解析后端端点的 docstring，供三处共用：

1. wiki-generate.py --sync-docstrings：把 docstring 回填进 openapi 缓存的 description
   （FastAPI 本来就把 docstring 原样放进 OpenAPI operation description，这里只是
   离线等价物；下次 --fetch-api 会从运行中的后端取到同样的值）。
2. wiki-lint.py：端点缺中文 docstring 时告警（防复发）。
3. 批量补 docstring 的一次性脚本（插入位置 = 函数体第一条语句之前）。

注意：docstring 必须是函数体第一条语句（def 参数列表之后），AST 判定与 FastAPI 一致。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BACKEND_ROUTER = REPO / "backend" / "app" / "api" / "router.py"
ENDPOINTS_DIR = REPO / "backend" / "app" / "api" / "v1" / "endpoints"

_DECORATOR_RE = re.compile(
    r"""@?router\.(get|post|put|delete|patch)\(\s*(['\"])([^'\"]+)\2"""
)


def _module_prefixes() -> dict[str, str]:
    """router.py 里 include_router(xxx.router, prefix="...") → {模块名: prefix}。"""
    out: dict[str, str] = {}
    text = BACKEND_ROUTER.read_text(encoding="utf-8-sig")
    for m in re.finditer(
        r'include_router\((\w+)\.router,\s*prefix="([^"]+)"', text
    ):
        out[m.group(1)] = m.group(2)
    return out


def scan_endpoints() -> list[dict]:
    """扫描全部端点。

    返回条目：{file, module, func, method, path, full_path, lineno,
    docstring, doc_is_chinese}。full_path 与 openapi 缓存的 key 一致
    （带 /api/v1 前缀；prefix 或子路径里的 {param} 原样保留）。
    """
    prefixes = _module_prefixes()
    results: list[dict] = []
    for py in sorted(ENDPOINTS_DIR.glob("*.py")):
        module = py.stem
        # router.py 的变量名 = 模块名去下划线后跟 router（约定：survey_router = survey.router）
        prefix = prefixes.get(module)
        if prefix is None:
            # 容错：变量名可能是 module 的变体（如 survey.py → surveys_router）
            for var, pref in prefixes.items():
                if var.rstrip("s") == module.rstrip("s") or var in module or module in var:
                    prefix = pref
                    break
        if prefix is None:
            continue
        try:
            tree = ast.parse(py.read_text(encoding="utf-8-sig"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            method = sub = None
            for dec in node.decorator_list:
                if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute):
                    m = _DECORATOR_RE.match(ast.unparse(dec)[:200])
                    if m:
                        method, sub = m.group(1).upper(), m.group(3)
                        break
            if not method:
                continue
            doc = ast.get_docstring(node, clean=True)
            full = f"/api/v1{prefix}{sub}"
            results.append(
                {
                    "file": str(py.relative_to(REPO)),
                    "module": module,
                    "func": node.name,
                    "method": method,
                    "path": sub,
                    "full_path": full,
                    "lineno": node.lineno,
                    "docstring": doc or "",
                    "doc_is_chinese": bool(doc and re.search(r"[\u4e00-\u9fff]", doc)),
                }
            )
    return results


def sync_openapi_cache(cache_path: Path) -> tuple[int, int]:
    """把源码 docstring 回填进 openapi 缓存的 operation.description。

    只对缓存里已有、且源码有 docstring 的 (method, path) 生效；
    返回 (更新数, 缓存条目总数)。路径带参数占位符，需按 {name} 对齐。
    """
    import json

    spec = json.loads(cache_path.read_text(encoding="utf-8"))
    # 缓存 key 归一化索引：去掉 /api/v1 前缀便于与源码 prefix+sub 匹配
    endpoints = scan_endpoints()
    updated = 0
    for ep in endpoints:
        if not ep["docstring"]:
            continue
        rel = ep["full_path"][len("/api/v1"):]
        key = f"/api/v1{rel}"
        ops = spec.get("paths", {}).get(key)
        if not ops:
            continue
        op = ops.get(ep["method"].lower())
        if op is None:
            continue
        if op.get("description") != ep["docstring"]:
            op["description"] = ep["docstring"]
            updated += 1
    cache_path.write_text(
        json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n"
    )
    return updated, len(spec.get("paths", {}))


if __name__ == "__main__":
    import sys

    sys.stdout.reconfigure(encoding="utf-8")
    eps = scan_endpoints()
    missing = [e for e in eps if not e["doc_is_chinese"]]
    print(f"端点总数 {len(eps)}，缺中文 docstring {len(missing)}")
    for e in missing:
        print(f'{e["file"]}:{e["lineno"]} {e["method"]} {e["path"]} {e["func"]}')
