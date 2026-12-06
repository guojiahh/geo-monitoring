#!/usr/bin/env python3
"""W8 渲染(html)：v2 fixture 渲出单文件自包含 HTML——设计 token 生效、零外链、
三大加权指标齐、<details> 证据折叠、加权公式印出、缺字段兜底、无 None 泄漏。"""
import copy
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geo import report_html  # noqa: E402

results = json.loads((ROOT / "fixtures" / "results.sample.json").read_text(encoding="utf-8"))
html = report_html.render_html(results)
assert isinstance(html, str) and html.strip(), "render_html must return non-empty str"
assert html.lstrip().lower().startswith("<!doctype html>"), "单文件 HTML 必须自带 doctype"

# 1) 三大加权指标数字置顶可见（露出率 80.0% / 排名 1.3 / 推荐值 0.68），带 n=
for v in ["80.0%", "1.3", "0.68"]:
    assert v in html, "缺三大指标数字: {}".format(v)
assert "n=" in html, "指标必须带样本量 n="

# 2) 设计 token 生效（原样 CSS 变量）
assert "#1659E5" in html, "--blue token 未生效"
assert "#FF7A00" in html, "--orange token 未生效"
assert "PingFang" in html, "中文主字体必须是 PingFang 栈"

# 3) 单文件自包含：script/link/img/iframe 标签内零外链；无外部 CSS 资源
for m in re.finditer(r"<(?:script|link|img|iframe)\b[^>]*>", html, re.I):
    tag = m.group(0)
    assert "http://" not in tag and "https://" not in tag, "外链资源: {}".format(tag)
assert "url(http" not in html and "url('http" not in html and 'url("http' not in html
assert "@import" not in html, "禁用 @import 外部样式"

# 4) 结构件：原生 details 折叠、两大杀手锏节、加权口径与公式、横幅与落款
assert "<details" in html, "证据折叠必须用原生 details"
assert "梯度漏斗" in html and "双模型对比" in html, "两大杀手锏节必须在"
assert "加权口径" in html and "加权公式" in html, "权重与公式必须印出，不给黑箱数"
assert "GEO 摸底诊断报告" in html, "顶部品牌横幅标题"
assert "GEO-Scope" in html, "默认署名"
assert "所有数据来自真实接口调用" in html, "附录须含真实数据可复核声明"
assert "落差解读" in html and "40.0" in html, "漏斗落差解读须自动生成"

# 5) 高亮样式挂载点：目标品牌行 / 加权行 / L4 橙色强调
assert "row-brand" in html and "row-weighted" in html, "品牌行与加权行高亮 class"
assert "l4" in html, "L4 条形橙色强调 class"

# 5b) v2.2 新组件：检索行为节、结局分布表、意图切片表、原始回复内嵌、题库版本
assert "检索行为" in html and "检索词层品牌心智" in html, "检索行为节缺席"
assert "结局分布（自然口径）" in html and "提及·推荐" in html, "四态结局表缺席"
assert "意图切片" in html and "选购与适配筛选" in html, "意图切片表缺席"
assert "原始回复速查" in html, "原始回复内嵌折叠缺席"
assert "推荐：1. " in html, "原始回答全文须内嵌（fixture q001 免费版）"
# v2.5 提及高亮：品牌橙标(hl-b)/竞品蓝标(hl-c)，就地包住原文中的品牌名
assert re.search(r'<mark class="hl-c"[^>]*>白鲸英语</mark>', html), "竞品提及未高亮"
assert re.search(r'<mark class="hl-b"[^>]*>青禾英语</mark>', html), "品牌提及未高亮"
assert "青禾英语 口碑 评价" in html, "逐条检索词须内嵌展示"
assert "0940032ee02c" in html, "题库版本哈希须印出"
assert "意图分组规则" in html, "分组规则须可查"

# 6) 字段缺失兜底：删 impressions 与 sources 后不崩，三大数仍在
crippled = copy.deepcopy(results)
del crippled["impressions"]
del crippled["sources"]
html2 = report_html.render_html(crippled)
assert "80.0%" in html2 and "梯度漏斗" in html2

# 7) 无 None 泄漏（含极端空输入）
assert "None" not in html, "HTML 不得出现 None 字样"
assert "None" not in html2, "兜底渲染不得出现 None 字样"
html3 = report_html.render_html({})
assert isinstance(html3, str) and "GEO 摸底诊断报告" in html3 and "None" not in html3

print("report_html OK")
