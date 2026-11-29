"""验收：调查单位（机构）字典默认值改为「坤元智图（请在字典中设置）」。

对开发库直接验证三条：
  1. 旧默认值「江苏中天吉奥信息技术股份有限公司」的条目被刷成新默认值；
  2. 重复执行 _seed_survey_org_setting 幂等（值不变、不产生重复行）；
  3. 人工自定义的取值不受影响。

跑法： runtime/windows/python/python.exe scripts/_verify_survey_org_default.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / "runtime" / ".state" / "runtime.env"


def load_env() -> dict[str, str]:
    # 源码/配置文件带 BOM，必须用 utf-8-sig
    data: dict[str, str] = {}
    for line in ENV_PATH.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = value.strip()
    return data


env = load_env()
os.environ["DATABASE_HOST"] = env["DATABASE_HOST"]
os.environ["DATABASE_PORT"] = env["DATABASE_PORT"]
os.environ["DATABASE_USER"] = env["DATABASE_USER"]
os.environ["DATABASE_PASSWORD"] = env["DATABASE_PASSWORD"]
os.environ["DATABASE_NAME"] = env["DATABASE_NAME"]

sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import delete, select  # noqa: E402

from app.db.migrations import _seed_survey_org_setting  # noqa: E402
from app.db.session import engine, SessionLocal  # noqa: E402
from app.models.dictionary import DictionaryItem  # noqa: E402

OLD = "江苏中天吉奥信息技术股份有限公司"
NEW = "坤元智图（请在字典中设置）"
CUSTOM = "验收临时自定义单位-勿删"

failures: list[str] = []


def rows() -> list[DictionaryItem]:
    with SessionLocal() as db:
        return list(
            db.scalars(
                select(DictionaryItem).where(DictionaryItem.dict_type == "survey_org")
            ).all()
        )


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  {detail}" if detail else ""))
    if not ok:
        failures.append(name)


# 清理上次验收可能残留的临时行
with SessionLocal() as db:
    db.execute(
        delete(DictionaryItem).where(
            DictionaryItem.dict_type == "survey_org",
            DictionaryItem.item_name == CUSTOM,
        )
    )
    db.commit()

before = rows()
print(f"执行前 survey_org 条目：{[(r.item_value, r.item_name) for r in before]}")

# 造一条"人工自定义"行，验证迁移不碰它
with SessionLocal() as db:
    db.add(
        DictionaryItem(
            dict_type="survey_org",
            dict_name="调查单位（机构）",
            item_value="custom",
            item_name=CUSTOM,
            sort_order=99,
            enabled=False,
            remark="验收临时行",
        )
    )
    db.commit()

_seed_survey_org_setting(engine)  # 第一次：应刷旧默认值 + 缺则补
_seed_survey_org_setting(engine)  # 第二次：幂等

after = rows()
names = [r.item_name for r in after]
defaults = [r for r in after if r.item_value == "default"]

check("存在 item_value=default 的条目", len(defaults) >= 1)
check("默认值已是新占位文案", any(r.item_name == NEW for r in defaults), str(names))
check("旧默认值已被清除", all(r.item_name != OLD for r in after))
check("重复执行幂等（无重复行）", len(after) == len(before) + 1, f"{len(before)} -> {len(after)}")
check("人工自定义值不受影响", CUSTOM in names)

# 清理验收临时行
with SessionLocal() as db:
    db.execute(
        delete(DictionaryItem).where(
            DictionaryItem.dict_type == "survey_org", DictionaryItem.item_name == CUSTOM
        )
    )
    db.commit()

final = rows()
check("清理后库中只剩正常条目", all(r.item_name != CUSTOM for r in final))

if failures:
    print(f"\n验收失败 {len(failures)} 项：{failures}")
    sys.exit(1)
print("\n全部通过 ✔")
