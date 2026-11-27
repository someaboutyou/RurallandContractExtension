"""承包方 / 家庭成员数据质量校验规则（编排层工具的判定内核）。

这里集中"填写有没有问题"的业务判定口径，输入统一为承包方详情 dict
（来自主后端 ``GET /api/v1/contractors/{code}`` 的 ``familyMembers``），
输出结构化 issue 列表 —— LLM 只负责把 issue 组织成人话，不做判断。

**规则目录（id/severity/口径）的唯一事实源是 wiki/pages/rules/data-quality.md**
（生成到 rules_meta.generated.py）。本文件只实现"检测"：每个 issue 打上
规则 id，severity 从 RULE_META 取。改口径/加规则先改 wiki 表，再
ingest → generate → lint。
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from app.rules_meta import RULE_META

# GB 11643-1999 身份证校验位
_ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_ID_CHECK_CODES = "10X98765432"
_ID_RE = re.compile(r"^\d{17}[\dXx]$")

# 与户主关系（NY/T 2539 C.20）里代表"户主"的码
_HEAD_RELATION_CODES = {"02"}


def _severity(rule_id: str) -> str:
    """规则严重度，wiki 规则表为唯一事实源；META 缺项兜底 error（lint 保证不缺项）。"""
    return (RULE_META.get(rule_id) or {}).get("severity") or "error"


def check_id_number(id_no: str) -> str | None:
    """18 位身份证合法性检查，返回错误描述或 None（口径：wiki 规则 id_invalid）。"""
    id_no = (id_no or "").strip().upper()
    if not id_no:
        return "身份证号为空"
    if not _ID_RE.match(id_no):
        return "身份证号格式错误（应为 18 位数字，末位可为 X）"
    birth = id_no[6:14]
    try:
        date(int(birth[:4]), int(birth[4:6]), int(birth[6:8]))
    except ValueError:
        return f"身份证出生日期段无效（{birth[:4]}-{birth[4:6]}-{birth[6:8]}）"
    checksum = sum(int(a) * b for a, b in zip(id_no[:17], _ID_WEIGHTS))
    if _ID_CHECK_CODES[checksum % 11] != id_no[17]:
        return "身份证校验位不正确"
    return None


def _gender_from_id(id_no: str) -> str | None:
    """身份证第 17 位：奇数男、偶数女。"""
    if id_no and len(id_no) == 18 and id_no[:17].isdigit():
        return "1" if int(id_no[16]) % 2 else "2"
    return None


def check_household(contractor: dict[str, Any], relation_labels: dict[str, str]) -> dict[str, Any]:
    """对一户做数据质量体检。

    Args:
        contractor: 承包方详情（含 familyMembers 列表）。
        relation_labels: 与户主关系码 → 名称（来自字典接口）。
    Returns:
        {"passed": bool, "member_count": int, "issues": [...]}
        每个 issue 带 rule id（与 wiki 规则表一致）+ severity（RULE_META 给出）。
    """
    members = contractor.get("familyMembers") or []
    issues: list[dict[str, str]] = []

    def _issue(member: dict[str, Any], field: str, rule_id: str, problem: str) -> None:
        issues.append(
            {
                "member": member.get("name") or "(姓名为空)",
                "field": field,
                "rule": rule_id,
                "severity": _severity(rule_id),  # error=必填/事实错误, warning=建议核实
                "problem": problem,
            }
        )

    # ---- 逐成员检查 ----
    for m in members:
        name = (m.get("name") or "").strip()
        if not name:
            _issue(m, "name", "name_empty", "成员姓名为空")

        id_type = str(m.get("idType") or "").strip()
        id_no = (m.get("idNo") or "").strip().upper()
        if id_type in {"1", "居民身份证"} or (not id_type and id_no):
            err = check_id_number(id_no)
            if err:
                _issue(m, "idNo", "id_invalid", err)
            gender_by_id = _gender_from_id(id_no)
            gender = str(m.get("gender") or "").strip()
            if gender_by_id and gender and gender != gender_by_id:
                gender_label = {"1": "男", "2": "女"}.get(gender, gender)
                expected = {"1": "男", "2": "女"}[gender_by_id]
                _issue(m, "gender", "gender_mismatch", f"性别({gender_label})与身份证第 17 位({expected})不一致")

        relation = str(m.get("relationToHead") or "").strip()
        if not relation:
            _issue(m, "relationToHead", "relation_missing", "与户主关系未填写")
        elif relation_labels and relation not in relation_labels:
            _issue(m, "relationToHead", "relation_invalid", f"与户主关系码 {relation} 不在字典（NY/T 2539 C.20）中")

    # ---- 户级一致性 ----
    heads = [m for m in members if str(m.get("relationToHead") or "").strip() in _HEAD_RELATION_CODES]
    if members and len(heads) == 0:
        issues.append(
            {
                "member": "(整户)",
                "field": "relationToHead",
                "rule": "head_missing",
                "severity": _severity("head_missing"),
                "problem": "户内没有与户主关系为「户主」的成员",
            }
        )
    elif len(heads) > 1:
        issues.append(
            {
                "member": "、".join(m.get("name") or "?" for m in heads),
                "field": "relationToHead",
                "rule": "head_duplicate",
                "severity": _severity("head_duplicate"),
                "problem": f"户内有 {len(heads)} 名成员的关系是「户主」，只能有一个",
            }
        )

    seen_ids: dict[str, str] = {}
    seen_names: dict[str, int] = {}
    for m in members:
        id_no = (m.get("idNo") or "").strip().upper()
        name = (m.get("name") or "").strip()
        if id_no:
            if id_no in seen_ids:
                issues.append(
                    {
                        "member": name,
                        "field": "idNo",
                        "rule": "id_duplicate",
                        "severity": _severity("id_duplicate"),
                        "problem": f"身份证号与 {seen_ids[id_no]} 重复",
                    }
                )
            else:
                seen_ids[id_no] = name
        if name:
            seen_names[name] = seen_names.get(name, 0) + 1
    for name, count in seen_names.items():
        if count > 1:
            issues.append(
                {
                    "member": name,
                    "field": "name",
                    "rule": "name_duplicate",
                    "severity": _severity("name_duplicate"),
                    "problem": f"户内重名 {count} 人，请核实是否误录",
                }
            )

    return {"passed": not any(i["severity"] == "error" for i in issues), "member_count": len(members), "issues": issues}
