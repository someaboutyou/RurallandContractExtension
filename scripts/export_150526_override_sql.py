# -*- coding: utf-8 -*-
"""把 150526 变体 HTML 导出为现场可直接执行的 upsert SQL（不依赖 DB 连接）。

产出：datas/模板s/150526模板入库.sql
现场执行（任选其一）：
  psql -h 127.0.0.1 -p 15432 -U <用户> -d <库名> -f 150526模板入库.sql
  或用 Navicat/DBeaver 等工具打开执行。
幂等：重复执行只覆盖同一行。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "datas" / "模板s" / "150526地块调查表变体(cadastral-survey).html"
DST = ROOT / "datas" / "模板s" / "150526模板入库.sql"

content = SRC.read_text(encoding="utf-8")
assert "150526 定制" in content, "模板缺少 150526 标记，疑似拿错文件"

tag = "$tpl$"
while tag in content:
    tag = tag[:-1] + "$"  # 理论上不会走到

sql = f"""-- 150526（扎鲁特旗）地籍调查全册打印模板变体 入库脚本
-- 目标表：print_template_overrides（region_code=150526, template_key=cadastral-survey）
-- 幂等：重复执行覆盖同一行；入库即生效（打印时实时解析，后端无需重启）
-- 2026-12-03 版式（界址区错行 + 右侧列与类别勾选格同拍 + 记事/意见格留白行数与 8 行截断）

INSERT INTO print_template_overrides (region_code, template_key, content, updated_by, updated_at)
VALUES ('150526', 'cadastral-survey', {tag}
{content}
{tag}, '姜志伟', now())
ON CONFLICT (region_code, template_key)
DO UPDATE SET content = EXCLUDED.content, updated_by = EXCLUDED.updated_by, updated_at = now();

-- 回读验证：应返回 1 行且 content 长度 > 0
SELECT region_code, template_key, updated_by, updated_at, length(content) AS content_len
FROM print_template_overrides
WHERE region_code = '150526' AND template_key = 'cadastral-survey';
"""

DST.write_text(sql, encoding="utf-8")
print(f"[ok] 已生成 {DST}（content {len(content)} 字符）")
