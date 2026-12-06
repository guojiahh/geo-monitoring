#!/usr/bin/env python3
"""v2.2 意图分组 + 四态结局：关键词规则首中即归/兜底组；by_bucket 泛化分桶
（L4 剔除、聚合规则与 by_tier 一致）；outcome_dist 四态互斥完备、阈值边界、主体隔离。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geo import blend, intents, metrics  # noqa: E402

# 1) group_of：首中即归、兜底组、异形容错
assert intents.group_of({"intent": "品牌口碑求证"}) == "口碑与信任验证"
assert intents.group_of({"intent": "品牌价格对比(白鲸)"}) == "价格与预算决策", "价格组在对比组之前"
assert intents.group_of({"intent": "头部横向对比"}) == "对比与盘点"
assert intents.group_of({"intent": "假期补习选课"}) == "选购与适配筛选"
assert intents.group_of({"intent": "启蒙路径咨询"}) == intents.FALLBACK_GROUP
assert intents.group_of({}) == intents.FALLBACK_GROUP
assert intents.group_of(None) == intents.FALLBACK_GROUP
manifest = intents.rules_manifest()
assert [m["group"] for m in manifest] == [g for g, _ in intents.INTENT_GROUPS]
assert all(isinstance(m["keywords"], list) for m in manifest)

# 2) by_bucket：L4 剔除（bucket_of 返回 None 即不参与）、聚合与 by_tier 同规则
questions = [
    {"id": "q1", "tier": "L2", "intent": "品类选购推荐"},
    {"id": "q2", "tier": "L4", "intent": "品牌口碑求证"},
]
responses = [
    {"id": "q1-a-1", "question_id": "q1", "platform_tag": "a",
     "mentioned": True, "position": 1, "brand_order": ["青禾"]},
    {"id": "q2-a-1", "question_id": "q2", "platform_tag": "a",
     "mentioned": True, "position": 1, "brand_order": ["青禾"]},
]
subjects = {"青禾": ["青禾"]}
platforms = [{"tag": "a", "weight": 1.0}]
buckets = blend.by_bucket(
    questions, responses, {"青禾": []}, subjects, platforms,
    lambda q: None if q.get("tier") == "L4" else intents.group_of(q))
assert list(buckets) == ["选购与适配筛选"], buckets
assert buckets["选购与适配筛选"]["青禾"]["n"] == 1, "L4 的回答不得进入意图桶"
assert buckets["选购与适配筛选"]["青禾"]["exposure_rate"] == 1.0

# 3) outcome_dist：四态互斥完备（计数和 = n）、阈值边界（>=0.6 才算推荐）
rs = [
    {"id": "r1", "brand_order": ["青禾"], "answer_text": "青禾不错"},   # 有评分 0.6 → 推荐
    {"id": "r2", "brand_order": ["青禾"], "answer_text": "青禾一般"},   # 有评分 0.59 → 未推荐
    {"id": "r3", "brand_order": ["青禾"], "answer_text": "青禾……"},    # 无评分 → 未评
    {"id": "r4", "brand_order": ["白鲸"], "answer_text": "白鲸好"},     # 未提及 → 未露出
]
scores = [
    {"response_id": "r1", "recommend_value": 0.6},
    {"response_id": "r2", "recommend_value": 0.59},
    {"response_id": "r9", "recommend_value": 0.9},  # 关联不上的评分忽略
]
d = metrics.outcome_dist(rs, scores, ["青禾"])
assert d["n"] == 4 and d["threshold"] == metrics.RECOMMEND_THRESHOLD
assert d["提及·推荐"] == 1 and d["提及·未推荐"] == 1
assert d["提及·未评"] == 1 and d["未露出"] == 1
assert sum(d[k] for k in metrics.OUTCOME_ORDER) == d["n"], "四态必须互斥完备"

# 4) 主体隔离：白鲸视角同一批回答，评分表是青禾的 → 白鲸提及但未评
d2 = metrics.outcome_dist(rs, [], ["白鲸"])
assert d2["未露出"] == 3 and d2["提及·未评"] == 1

# 5) 空输入不崩
d3 = metrics.outcome_dist([], [], [])
assert d3["n"] == 0 and sum(d3[k] for k in metrics.OUTCOME_ORDER) == 0

print("intents+outcomes v2.2 OK")
