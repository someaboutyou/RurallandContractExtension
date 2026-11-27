"""验证：证件类型 C.15 / 承包方类型 C.16 / 与户主关系 C.20 值域对齐国标。

背景（2026-11-24 排查，与「共有人 C.19」同类问题的收口）：
  - 前端多处硬编码证件类型 1身份证/2户口簿/3军官证，国标 C.15 是
    1身份证/2军官证/3机构代码证/4户口簿/5护照/9其他；
  - MaintainMembersDialog 关系硬编码 01本人/02配偶/03子女…，而 C.20 是
    02=户主、10配偶、80其他（选"配偶"会存成户主）；
  - 新增成员默认关系码 '09' 不在字典（应 '80'）；
  - 合同模板 ZJLX_MAP / CBF_TYPE_MAP 与字典错位。

做两件事（不需要数据库）：
  A. 后端映射表 == 字典预设（C.15 / C.16 / C.20 兜底映射派生）；
  B. 前端关键文件静态断言：旧值域模式不得再出现。

跑法（必须用带依赖的那个解释器）：
  runtime/windows/python/python.exe scripts/_verify_c15_c20_align.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
# contract_template_service 依赖 app.config 读 .env，先给默认值避免炸
os_environ_backup = {}
import os  # noqa: E402

for k, v in {
    "DATABASE_HOST": "localhost",
    "DATABASE_PORT": "15432",
    "DATABASE_USER": "postgres",
    "DATABASE_PASSWORD": "postgres",
    "DATABASE_NAME": "erlunyanbao",
}.items():
    os_environ_backup[k] = os.environ.get(k)
    os.environ.setdefault(k, v)

from app.db.dictionary_presets import NYT2539_APPENDIX_C_DICTIONARY_ITEMS  # noqa: E402

checks: list[dict] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    checks.append({"name": name, "ok": bool(ok), "detail": str(detail)})
    print(("PASS " if ok else "FAIL ") + name + (f"  | {detail}" if detail else ""))


def preset_dict(dict_type: str) -> dict[str, str]:
    """从预设常量取 {码: 名称}；元组结构 = (类型, 字典名, 码, 名称, 排序, 备注)。"""
    return {
        v: n
        for t, _, v, n, _, _ in NYT2539_APPENDIX_C_DICTIONARY_ITEMS
        if t == dict_type
    }


# ---- A. 后端映射表 ----------------------------------------------------------
import app.services.contract_template_service as cts  # noqa: E402

c15 = preset_dict("nyt2539_c15_id_document_type")
c16 = preset_dict("nyt2539_c16_contractor_type")
c20 = preset_dict("nyt2539_c20_relation_to_head")
check("前置：字典预设非空", bool(c15) and bool(c16) and bool(c20), f"C15={len(c15)} C16={len(c16)} C20={len(c20)}")

zl = {k: v for k, v in cts.ZJLX_MAP.items()}
check("A1. 合同模板 ZJLX_MAP == C.15", zl == c15, f"差异: {dict(set(zl.items()) ^ set(c15.items()))}")

cbf = dict(cts.CBF_TYPE_MAP)
check("A2. 合同模板 CBF_TYPE_MAP == C.16", cbf == c16, f"差异: {dict(set(cbf.items()) ^ set(c16.items()))}")

check(
    "A3. C.20 口径：02=户主、10=配偶、80=其他",
    c20.get("02") == "户主" and c20.get("10") == "配偶" and c20.get("80") == "其他",
    "",
)
from app.services.relation_codes import HEAD_RELATION_PRIORITY  # noqa: E402

check(
    "A4. relation_codes 户主判定口径（02 优先、01 次选）",
    HEAD_RELATION_PRIORITY == ("02", "01"),
    f"实际: {HEAD_RELATION_PRIORITY}",
)

# ---- B. 前端静态断言 --------------------------------------------------------
FRONTEND = ROOT / "frontend" / "src"
BANNED_PATTERNS = [
    # (文件, 禁止出现的旧值域模式)
    ("components/survey/ContractorMemberPanel.vue", ['label="户口簿" value="2"', 'label="军官证" value="3"', 'relationToHead: "09"']),
    ("components/survey/MaintainMembersDialog.vue", ['label="配偶" value="02"', 'relationToHead: "09"', 'relationToHead: "09"']),
    ("components/survey/ContractorInfoPanel.vue", ['"2": "户口簿"']),
    ("mobile/components/MemberEditPopup.vue", ['label: "户口簿", value: "2"', 'relationToHead: "09"']),
    ("mobile/views/MobileTaskDetailView.vue", ['"2": "户口簿"']),
    ("components/survey/view/IssuerSurveyDialog.vue", ['label="户口簿" value="2"']),
]
for rel, patterns in BANNED_PATTERNS:
    text = (FRONTEND / rel).read_text(encoding="utf-8-sig")
    hits = [p for p in patterns if p in text]
    check(f"B. {rel} 无旧值域残留", not hits, f"命中: {hits}" if hits else "")

# MaintainMembersDialog 必须走字典
mm = (FRONTEND / "components/survey/MaintainMembersDialog.vue").read_text(encoding="utf-8-sig")
check(
    "B+. MaintainMembersDialog 关系选项走 C.20 字典",
    "nyt2539_c20_relation_to_head" in mm and 'label="配偶" value="02"' not in mm,
    "",
)

# ---- C. 地块字段（dklb C.7 / cbjyqqdfs C.10 / sfjbnt·sfqqqg C.19） -----------
ap = (FRONTEND / "components/survey/AddParcelDialog.vue").read_text(encoding="utf-8-sig")
check(
    "C1. AddParcelDialog 取得方式走 C.10 字典（无 001/002）",
    'nyt2539_c10_right_acquire_method' in ap and 'value="001"' not in ap and 'value="002"' not in ap and '"110"' in ap,
    "",
)
check(
    "C2. AddParcelDialog 地块类别 = C.7 全量（无 01耕地 分支）",
    'label="承包地块" value="10"' in ap and 'label="耕地" value="01"' not in ap and 'value="23"' in ap,
    "",
)
check(
    "C3. AddParcelDialog sfjbnt/sfqqqg 否=2（C.19）",
    ap.count('<el-option label="否" value="2" />') >= 2 and '<el-option label="否" value="0" />' not in ap,
    "",
)
pi = (FRONTEND / "components/survey/ParcelInfoPanel.vue").read_text(encoding="utf-8-sig")
check(
    "C4. ParcelInfoPanel sfjbnt 否=2",
    '<el-option label="否" value="2" />' in pi and '<el-option label="否" value="0" />' not in pi,
    "",
)
rp = (FRONTEND / "components/survey/RemoveParcelDialog.vue").read_text(encoding="utf-8-sig")
check(
    "C5. RemoveParcelDialog 地块类别显示走 C.7 字典（无 dklbMap）",
    "nyt2539_c07_parcel_category" in rp and "dklbMap" not in rp,
    "",
)
po = (ROOT / "backend" / "app" / "services" / "survey" / "parcel_ops.py").read_text(encoding="utf-8-sig")
check(
    "C6. parcel_ops 基本农田比对否=2（C.19）",
    'new_value = "1" if intersects else "2"' in po and 'else "0"' not in po.split("intersects else")[-1][:60],
    "",
)

# ---- 结果 -------------------------------------------------------------------
failed = [c for c in checks if not c["ok"]]
print(f"\n共 {len(checks)} 项，通过 {len(checks) - len(failed)} 项，失败 {len(failed)} 项")
RESULT_PATH = ROOT / "runtime" / ".state" / "_verify_c15_c20_result.json"
RESULT_PATH.parent.mkdir(parents=True, exist_ok=True)
RESULT_PATH.write_text(json.dumps({"exit": 1 if failed else 0, "checks": checks}, ensure_ascii=False, indent=2), encoding="utf-8")
sys.exit(1 if failed else 0)
