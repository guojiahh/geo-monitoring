#!/usr/bin/env python3
"""W8 渲染(md)：v2 fixtures 渲出全部 8 节且顺序正确；三大数取加权口径；
梯度漏斗（L1~L4 + 落差解读）与双模型对比（权重列+加权行）齐备；缺字段兜底；无 None 泄漏。"""
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geo import report  # noqa: E402

results = json.loads((ROOT / "fixtures" / "results.sample.json").read_text(encoding="utf-8"))
md = report.render(results)
assert isinstance(md, str) and md.strip(), "render must return non-empty str"

# 1) 八节标题齐全且顺序正确（index 缺节会直接 ValueError）
headings = ["## 0 数据概况", "## 1 核心GEO指标", "## 2 梯度漏斗", "## 3 双模型对比",
            "## 4 竞品对比", "## 5 信源分析", "## 6 印象与建议", "## 附录 证据链"]
for h in headings:
    assert h in md, "缺节标题: {}".format(h)
idx = [md.index(h) for h in headings]
assert idx == sorted(idx), "section order wrong: {}".format(list(zip(headings, idx)))

# 2) 头部露出/排名取自然口径（metrics.natural.weighted），推荐值取全口径；印出加权口径
core = md[md.index("## 1 核心GEO指标"):md.index("## 2 梯度漏斗")]
assert "自然露出率 60.0%" in core, "自然露出率 0.6 应渲为 60.0%"
assert "自然排名 2.0" in core, "自然排名应保留 1 位小数（fixture=2.0）"
assert "0.68" in core, "推荐值（全口径）应保留 2 位小数"
assert "全口径露出率" in core and "80.0%" in core, "全口径露出仅作对照仍须印出"
assert "加权口径" in md, "必须注明加权口径"
assert "豆包免费版60%" in md and "豆包Pro40%" in md, "加权口径必须印出各平台权重"
assert "n=" in md and "data/raw/" in md, "指标必须带 n= 且注明可复核路径"

# 3) 梯度漏斗：紧跟核心指标，L2/L4 层数据 + 层定义 + 落差解读（L4-最低非L4层=40pp）
funnel = md[md.index("## 2 梯度漏斗"):md.index("## 3 双模型对比")]
assert "L2 品类" in funnel and "L4 品牌直询" in funnel, "漏斗须含层标签"
assert "L1 泛需求" in funnel and "L3 场景约束" in funnel, "四层全列（无数据层以 — 兜底）"
assert "60.0%" in funnel, "L2 露出率 0.6 应渲为 60.0%"
assert "100.0%" in funnel, "L4 露出率 1.0 应渲为 100.0%"
assert "落差解读" in funnel and "40.0" in funnel, "须自动生成 L4 与最低非 L4 层的落差解读"

# 4) 双模型对比：双平台行（label/权重）+ 加权行并排
plat = md[md.index("## 3 双模型对比"):md.index("## 4 竞品对比")]
assert "豆包免费版" in plat and "豆包Pro" in plat, "双平台行必须齐"
assert "60%" in plat and "40%" in plat, "权重列必须印出"
assert "加权合成" in plat and "80.0%" in plat, "加权行与分平台明细并排展示"
assert "100.0%" in plat and "50.0%" in plat, "分平台露出率明细不得缺席"

# 5) 竞品矩阵切自然口径（L1–L3 公平战场）：目标品牌加粗、竞品在列
matrix = md[md.index("## 4 竞品对比"):md.index("## 5 信源分析")]
assert "**青禾思维**" in matrix, "目标品牌行应加粗"
assert "白鲸英语" in matrix, "竞品矩阵缺主体: 白鲸英语"
assert "60.0%" in matrix and "100.0%" in matrix, "矩阵应为自然口径数据（青禾0.6/白鲸1.0）"
assert "自然" in matrix, "矩阵须注明自然口径"

# 6) 信源表含知乎；v2.2 检索行为小节在信源节内（触发率+品牌心智+高频词）
src = md[md.index("## 5 信源分析"):md.index("## 6 印象与建议")]
assert "知乎" in src and "zhihu.com" in src, "信源表应含知乎及其域名"
assert "检索行为" in src and "触发率" in src, "v2.2 检索行为小节缺席"
assert "检索词层品牌心智" in src, "检索词层品牌命中表缺席"
assert "青禾英语" in src, "高频检索词段应含 fixture 中的品牌词"

# 6b) v2.2 结局分布（竞品节内）与意图切片（漏斗节内）
matrix2 = md[md.index("## 4 竞品对比"):md.index("## 5 信源分析")]
assert "结局分布" in matrix2 and "提及·推荐" in matrix2, "四态结局表缺席"
assert "点名语境（L4）" in matrix2, "L4 点名口径结局须单独注明"
funnel2 = md[md.index("## 2 梯度漏斗"):md.index("## 3 双模型对比")]
assert "意图切片" in funnel2 and "选购与适配筛选" in funnel2, "意图切片表缺席"

# 6c) v2.2 题库版本（概况表+附录）与意图分组规则（附录）
assert "题库版本" in md and "0940032ee02c" in md, "题库版本哈希须印出"
assert "意图分组规则" in md and "首中即归" in md, "分组规则须印出保证可复盘"

# 7) 附录：平台清单 + 加权公式
app = md[md.index("## 附录 证据链"):]
assert "加权公式" in app, "附录必须印出加权公式"
assert "doubao-seed-2-1-turbo-260628" in app and "doubao-seed-2-1-pro-260628" in app, "附录须列平台模型清单"

# 8) 字段缺失兜底：删 impressions 与 sources 后仍渲染且核心节完整
crippled = copy.deepcopy(results)
del crippled["impressions"]
del crippled["sources"]
md2 = report.render(crippled)
for kw in ["核心GEO指标", "露出率", "平均排名", "推荐值", "梯度漏斗", "双模型对比"]:
    assert kw in md2, "缺字段时核心内容仍必须在: {}".format(kw)

# 9) 无 None 泄漏（空值全部被格式化处理）
assert "None" not in md, "报告不得出现 None 字样"
assert "None" not in md2, "兜底渲染不得出现 None 字样"

# 10) 极端兜底：空 dict 也不崩、无 None
md3 = report.render({})
assert "核心GEO指标" in md3 and "梯度漏斗" in md3 and "None" not in md3

print("report v2 OK")
