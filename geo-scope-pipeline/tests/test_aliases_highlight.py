#!/usr/bin/env python3
"""v2.5 变体生成器 + 提及高亮（FireGEO 对标引进，中文适配）：
变体=全半角/去空格/括号拆分/连字符，短串防误报；高亮区间非重叠、长匹配优先、转义安全。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geo import aliases, highlight, report_html  # noqa: E402

# ── aliases.expand ──
# 1) 括号拆分 + 去空格 + 保序去重
v = aliases.expand(["白鲸思维（白鲸AI学）", "xBUDS 耳机"])
assert "白鲸思维（白鲸AI学）" in v and "白鲸思维" in v and "白鲸AI学" in v
assert "xBUDS耳机" in v, "中英混写去空格变体缺失"
assert v[0] == "白鲸思维（白鲸AI学）", "原名必须保序在前"
assert len(v) == len({x.casefold() for x in v}), "casefold 去重失效"

# 2) 全角→半角（全角字母/空格常见于粘贴文案）
v2 = aliases.expand(["ｘＢＵＤＳ　Ｐｒｏ"])
assert "xBUDS Pro" in v2 and "xBUDSPro" in v2

# 3) 短串防误报：单字变体一律不产出
v3 = aliases.expand(["青禾（花）", "A-B"])
assert "花" not in v3, "单字变体是 substring 误报炸弹"
assert "AB" in v3
assert all(len(x) >= 2 for x in v3)

# 4) 空输入/异形容错
assert aliases.expand([]) == [] and aliases.expand([None, "  "]) == []

# ── highlight.spans ──
subj = {"青禾思维": ["青禾思维", "青禾英语", "青禾"], "白鲸英语": ["白鲸英语", "白鲸"]}
text = "推荐白鲸英语和青禾英语，白鲸的AI课不错"
sp = highlight.spans(text, subj)
got = [(text[s:e], n) for s, e, n in sp]
# 5) 长匹配优先：位置2 命中「白鲸英语」而非「白鲸」；后文单独的「白鲸」也命中
assert ("白鲸英语", "白鲸英语") in got and ("青禾英语", "青禾思维") in got
assert ("白鲸", "白鲸英语") in got, "独立短别名应命中"
# 6) 区间非重叠且升序
ends = 0
for s, e, _ in sp:
    assert s >= ends, "区间重叠"
    ends = e

# 7) 大小写不敏感（与 metrics casefold 口径一致）
sp2 = highlight.spans("我用XBUDS开会", {"星辰": ["xBUDS"]})
assert sp2 and sp2[0][2] == "星辰"

# 8) 空输入不炸
assert highlight.spans("", subj) == [] and highlight.spans("x", {}) == []

# ── report_html._hl_answer：转义与高亮互不污染 ──
h = report_html._hl_answer('推荐<b>白鲸英语</b> & "青禾"', "青禾思维", subj)
assert "&lt;b&gt;" in h and "&amp;" in h, "非高亮段必须转义"
assert '<mark class="hl-c"' in h and ">白鲸英语</mark>" in h, "竞品蓝标"
assert '<mark class="hl-b"' in h and ">青禾</mark>" in h, "品牌橙标"
assert "<b>" not in h.replace("<b>斑", "PLACEHOLDER"), "原文标签不得穿透"

print("aliases+highlight v2.5 OK")
