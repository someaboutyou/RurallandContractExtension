# -*- coding: utf-8 -*-
"""导入 150526（扎鲁特旗）县级打印模板变体。

把 datas/模板s/150526地块调查表变体(cadastral-survey).html 写入
print_template_overrides（region_code=150526, template_key=cadastral-survey），
走 contract_template_admin_service.save_print_template_override —— 保存前会做
Jinja 语法 + 样例上下文试渲染双重校验，与「模板管理页」手工保存同一入口。

前置：本机 PG（15432）与后端依赖的库已启动（双击 scripts/start-postgres 或
start-backend 后再跑）。重复执行安全（同键 upsert 覆盖）。

跑法：
  runtime/windows/python/python.exe scripts/import_150526_template.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / "runtime" / ".state" / "runtime.env"
VARIANT_PATH = ROOT / "datas" / "模板s" / "150526地块调查表变体(cadastral-survey).html"
REGION_CODE = "150526"
TEMPLATE_KEY = "cadastral-survey"
UPDATED_BY = "姜志伟"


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


def main() -> int:
    if not VARIANT_PATH.is_file():
        print(f"[FAIL] 变体文件不存在：{VARIANT_PATH}")
        return 1
    content = VARIANT_PATH.read_text(encoding="utf-8")

    env = load_env()
    for key, value in env.items():
        os.environ.setdefault(key, value)

    # ⛔ env 注入必须在 import app 之前（config 在 import 时读取环境）
    sys.path.insert(0, str(ROOT / "backend"))

    from app.db.session import SessionLocal
    from app.services import contract_template_admin_service as admin_mod
    from app.services.print_template_resolver import resolve_print_template

    admin = admin_mod.contract_template_admin_service
    db = SessionLocal()
    try:
        region = admin._require_region(db, REGION_CODE)
        print(f"[ok] 区域节点：{region.code} {region.name}（level={region.level}）")

        row = admin.save_print_template_override(
            db, TEMPLATE_KEY, REGION_CODE, content, updated_by=UPDATED_BY,
        )
        print(f"[ok] 变体已保存：{row['key']} @ {row['regionCode']} "
              f"updatedAt={row['updatedAt']}")

        # 回读验证：150526 的组级业务码应命中县级变体
        probe = resolve_print_template(db, TEMPLATE_KEY, REGION_CODE + "2072010000001")
        hit = probe["hit"]
        marker_ok = "150526 定制" in probe["source"]
        print(f"[ok] 解析回读：hit={hit} region={probe['regionCode']} "
              f"含变体标记={marker_ok}")
        if hit != "county" or not marker_ok:
            print("[FAIL] 回读结果不符预期")
            return 1
        print("[DONE] 导入完成。管理页选择适用范围=扎鲁特旗即可预览该变体。")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
