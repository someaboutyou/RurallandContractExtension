---
kind: rules
source: orchestrator/app/rules.py
---

# 业务规则：承包方 / 家庭成员数据体检

> 判定内核唯一实现：`orchestrator/app/rules.py`（check_household）。
> 本页是口径的**人读版 + 对账基准**；改口径必须代码与本页同一次 ingest 更新。
> 输入：`GET /contractors/{code}` 的 familyMembers；关系码标签来自字典 `nyt2539_c20_relation_to_head`。

## error 级（体检不通过）

> id 列是生成源：`wiki-generate.py` 把本表编译成 `orchestrator/app/rules_meta.generated.py`
> （RULE_META：id → severity/title/criteria），`rules.py` 的 issue 严重度与 rule 标识都取自它。
> **新增/改规则只改这里**，然后 ingest → generate → lint 三步走完。

| id | 规则 | 口径 |
|---|---|---|
| name_empty | 姓名为空 | 成员 name 为空 |
| id_invalid | 身份证非法 | 按 GB 11643-1999：18 位格式、出生日期段有效、校验位正确（idType 为 1/居民身份证，或未填类型但填了号） |
| relation_missing | 关系未填 | relationToHead 为空 |
| relation_invalid | 关系码无效 | relationToHead 不在字典 NY/T 2539 C.20 中（仅字典拉取成功时判） |
| head_missing | 户主缺失 | 户内没有 relationToHead = 02（户主）的成员 |
| head_duplicate | 户主多于一 | relationToHead = 02 的成员 > 1 |
| id_duplicate | 身份证重复 | 户内两人身份证号相同 |

## warning 级（建议核实，不影响 passed）

| id | 规则 | 口径 |
|---|---|---|
| gender_mismatch | 性别不一致 | 成员 gender 与身份证第 17 位奇偶（奇男偶女）不符 |
| name_duplicate | 户内重名 | 同名成员 > 1（可能误录） |

## 语义

- `passed` = 无任何 error 级 issue；warning 不影响。
- LLM 拿到 issue 列表后只负责组织成人话，**不做二次判断、不自行降级/升级严重度**。
- 反馈格式约定：按成员逐条点名（成员名 + 字段 + 问题），最后一句给整户结论。

## 与主后端口径的关系

- 主后端必填闸门（required-field-gate）是**录入时**的闸；本体检是**事后**质量核查。
  两者对"必填"的认定应一致（如姓名/关系/身份证），新增闸门字段时同步本页。
