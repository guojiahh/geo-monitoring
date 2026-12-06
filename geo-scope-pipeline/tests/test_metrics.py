#!/usr/bin/env python3
"""W3 指标评审：mention_and_rank/aggregate 与 fixtures 手算对照 + judge 在 stub LLM 下闭环。零依赖，不联网。"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geo import judge, metrics  # noqa: E402

ALL_BRANDS = {
    "学而思": ["学而思"],
    "青禾思维": ["青禾思维", "青禾"],
    "白鲸思维": ["白鲸思维", "白鲸"],
    "豆神教育": ["豆神教育"],
    "你拍一": ["你拍一"],
}
HUOHUA = ["青禾思维", "青禾"]

fx = json.loads((ROOT / "fixtures" / "normalized_responses.json").read_text())

# ---- mention_and_rank ----

# 1) items[0]：学而思→青禾思维→白鲸思维，目标位次 2
m = metrics.mention_and_rank(fx["items"][0]["answer_text"], HUOHUA, ALL_BRANDS)
assert m["mentioned"] is True, m
assert m["brand_order"] == ["学而思", "青禾思维", "白鲸思维"], m
assert m["position"] == 2, m

# 2) 短别名"青禾"也算提及；同品牌多别名命中只算一次、取最早位置
m2 = metrics.mention_and_rank("家长圈都说青禾的课不错，青禾思维小班互动强。", HUOHUA, ALL_BRANDS)
assert m2["mentioned"] and m2["position"] == 1, m2
assert m2["brand_order"].count("青禾思维") == 1, m2

# 3) 大小写不敏感
m3 = metrics.mention_and_rank(
    "SPARK Math is highly recommended over Banma.",
    ["spark math"], {"Spark Math": ["Spark Math"], "白鲸思维": ["banma"]})
assert m3["mentioned"] and m3["position"] == 1, m3
assert m3["brand_order"] == ["Spark Math", "白鲸思维"], m3

# 4) 未提及：items[2] 无青禾 → mentioned False / position None；其他品牌照常进 brand_order
m4 = metrics.mention_and_rank(fx["items"][2]["answer_text"], HUOHUA, ALL_BRANDS)
assert m4["mentioned"] is False and m4["position"] is None, m4
assert "青禾思维" not in m4["brand_order"], m4
assert m4["brand_order"] == ["学而思", "白鲸思维"], m4  # "学而思网校"/"白鲸" 别名命中

# 5) 空白别名不得在位置 0 假命中
m5 = metrics.mention_and_rank("没有提到任何品牌。", ["", "  "], ALL_BRANDS)
assert m5["mentioned"] is False and m5["position"] is None, m5

# 6) 目标品牌不在 all_brands：按首现位置插入虚拟位次，不改变 brand_order
m6 = metrics.mention_and_rank("先讲学而思，再讲猿辅导，最后白鲸。", ["猿辅导"], ALL_BRANDS)
assert m6["mentioned"] and m6["position"] == 2, m6
assert "猿辅导" not in m6["brand_order"], m6

# ---- aggregate（与 results.sample.v1.json 的 metrics 手算对照）----

sample = json.loads((ROOT / "fixtures" / "results.sample.v1.json").read_text())
resp, scr = sample["responses"], sample["scores"]

agg = metrics.aggregate(resp, scr, HUOHUA)
assert agg == {"exposure_rate": 1.0, "avg_rank": 1.5, "avg_recommend": 0.75, "n": 2}, agg
assert agg == sample["metrics"]["青禾思维"], agg

# 竞品：学而思只在 q01-1 位次1；竞品无自己的评分记录 → scores 传空 → avg_recommend None
agg2 = metrics.aggregate(resp, [], ["学而思"])
assert agg2 == {"exposure_rate": 0.5, "avg_rank": 1.0, "avg_recommend": None, "n": 2}, agg2
assert agg2 == sample["metrics"]["学而思"], agg2

# 全未提及：avg_rank 必须是 None 而非 0（未提及≠0分排名）；主品牌的 scores 不得被错误关联
agg3 = metrics.aggregate(resp, scr, ["豆神教育"])
assert agg3 == {"exposure_rate": 0.0, "avg_rank": None, "avg_recommend": None, "n": 2}, agg3
assert agg3 == sample["metrics"]["豆神教育"], agg3

# 空输入不崩
agg4 = metrics.aggregate([], [], HUOHUA)
assert agg4 == {"exposure_rate": 0.0, "avg_rank": None, "avg_recommend": None, "n": 0}, agg4

# 手算对照：文本提及但 brand_order 无位次 → 计露出不计位次；未提及回答的评分不得计入
resp5 = [
    {"id": "r1", "answer_text": "推荐青禾思维。", "brand_order": ["青禾思维"]},
    {"id": "r2", "answer_text": "青禾也不错，但榜单里没排它。", "brand_order": ["学而思"]},
    {"id": "r3", "answer_text": "只讲学而思。", "brand_order": ["学而思"]},
]
scr5 = [{"response_id": "r1", "recommend_value": 0.9},
        {"response_id": "r3", "recommend_value": 0.1}]
agg5 = metrics.aggregate(resp5, scr5, HUOHUA)
assert agg5["exposure_rate"] == 0.6667, agg5   # 2/3 保留4位
assert agg5["avg_rank"] == 1.0, agg5           # 只有 r1 有位次
assert agg5["avg_recommend"] == 0.9, agg5      # r3 未提及青禾，其评分被排除
assert agg5["n"] == 3, agg5

# ---- judge：stub LLM 全链路 ----

rp = judge.build_rubric_prompt()
for anchor in ("0~1", "JSON", "0.5", "0.8", "0.9", "锚点"):
    assert anchor in rp, "rubric prompt missing: " + anchor

RUBRIC = {"scale": "0~1", "levels": [
    {"score": 0.0, "label": "未提及或负面劝退"},
    {"score": 0.5, "label": "仅中性提及"},
    {"score": 0.8, "label": "正面推荐"},
    {"score": 0.9, "label": "强烈推荐/首选"},
]}

# parse_rubric：干净 JSON
r1 = judge.parse_rubric(json.dumps(RUBRIC, ensure_ascii=False))
assert r1["levels"][2]["score"] == 0.8, r1

# parse_rubric：markdown 代码块包裹 + 前后废话
wrapped = "好的，rubric 如下：\n```json\n%s\n```\n以上就是评分标准。" % json.dumps(RUBRIC, ensure_ascii=False)
assert judge.parse_rubric(wrapped) == RUBRIC

# parse_rubric：坏 JSON → ValueError 且带原文片段
bad = "抱歉我无法给出 JSON，让我再想想 {scale: 0~1 未闭合"
try:
    judge.parse_rubric(bad)
    raise AssertionError("bad rubric should raise ValueError")
except ValueError as e:
    assert bad[:50] in str(e), e

# build_score_prompt：rubric/原文/品牌/逐字引用要求全都在
answer = "青禾思维整体口碑不错，直播小班互动性强，但价格偏高。"
sp = judge.build_score_prompt(RUBRIC, answer, "青禾思维")
for piece in ("青禾思维", "整体口碑不错", "逐字", "recommend_value", "evidence_quote", "0~1"):
    assert piece in sp, "score prompt missing: " + piece

# score_response：预设纯 JSON
def stub_plain(prompt):
    assert "青禾思维" in prompt and answer in prompt  # prompt 确实被组装使用
    return '{"recommend_value": 0.8, "evidence_quote": "直播小班互动性强"}'

s1 = judge.score_response(stub_plain, RUBRIC, answer, "青禾思维")
assert s1 == {"recommend_value": 0.8, "evidence_quote": "直播小班互动性强"}, s1

# score_response：markdown 包裹 + 前后废话
def stub_md(prompt):
    return '评分如下：\n```json\n{"recommend_value": 0.5, "evidence_quote": "但价格偏高"}\n```\n完毕。'

s2 = judge.score_response(stub_md, RUBRIC, answer, "青禾思维")
assert s2 == {"recommend_value": 0.5, "evidence_quote": "但价格偏高"}, s2

# score_response：坏 JSON → ValueError 带原文片段
def stub_bad(prompt):
    return "我觉得大概还行吧，不太好打分。"

try:
    judge.score_response(stub_bad, RUBRIC, answer, "青禾思维")
    raise AssertionError("bad score should raise ValueError")
except ValueError as e:
    assert "我觉得大概还行吧" in str(e), e

# parse_score：越界 [0,1] → ValueError
for oob in ('{"recommend_value": 1.5, "evidence_quote": "x"}',
            '{"recommend_value": -0.1, "evidence_quote": "x"}'):
    try:
        judge.parse_score(oob)
        raise AssertionError("out-of-range should raise ValueError")
    except ValueError:
        pass

# parse_score：缺证据引文 → ValueError（严禁无证据评分）
try:
    judge.parse_score('{"recommend_value": 0.8}')
    raise AssertionError("missing evidence_quote should raise ValueError")
except ValueError:
    pass

print("metrics+judge OK")
