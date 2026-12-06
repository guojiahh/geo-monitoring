#!/usr/bin/env python3
"""W7 权重合成：combine/by_tier 与手算对照。零依赖，不联网。

手算口径：
- exposure 加权平均后 round 4；rank/recommend 不强制截断（浮点用 1e-9 容差比对）；
- 缺数平台（该指标为 None）在 rank/recommend 上权重重归一；
- 全 None → None；n = 各平台 n 之和。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geo import blend  # noqa: E402

PLATFORMS = [{"tag": "free", "label": "免费版", "weight": 0.6},
             {"tag": "pro", "label": "Pro", "weight": 0.4}]


def close(a, b, tol=1e-9):
    return a is not None and b is not None and abs(a - b) < tol


# ── 1) 两平台 0.6/0.4 全量数据：普通加权平均 ──
bp = {
    "free": {"X": {"exposure_rate": 1.0, "avg_rank": 1.5, "avg_recommend": 0.8, "n": 2}},
    "pro":  {"X": {"exposure_rate": 0.5, "avg_rank": 1.0, "avg_recommend": 0.5, "n": 2}},
}
w = blend.combine(bp, PLATFORMS)["X"]
assert w["exposure_rate"] == 0.8, w                       # 0.6*1.0 + 0.4*0.5
assert close(w["avg_rank"], 0.6 * 1.5 + 0.4 * 1.0), w     # 1.3
assert close(w["avg_recommend"], 0.6 * 0.8 + 0.4 * 0.5), w  # 0.68
assert w["n"] == 4, w

# ── 2) rank 缺一平台（pro 全程未提及 → avg_rank=None）：权重重归一 ──
bp2 = {
    "free": {"X": {"exposure_rate": 1.0, "avg_rank": 1.5, "avg_recommend": 0.8, "n": 2}},
    "pro":  {"X": {"exposure_rate": 0.0, "avg_rank": None, "avg_recommend": None, "n": 2}},
}
w2 = blend.combine(bp2, PLATFORMS)["X"]
assert close(w2["avg_rank"], 1.5), w2          # 0.6*1.5 / 0.6 —— 不被缺数平台拖偏
assert close(w2["avg_recommend"], 0.8), w2     # 同理重归一
assert w2["exposure_rate"] == 0.6, w2          # exposure 不重归一：0.6*1.0 + 0.4*0.0
assert w2["n"] == 4, w2

# ── 3) 全 None → None ──
bp3 = {
    "free": {"X": {"exposure_rate": 0.0, "avg_rank": None, "avg_recommend": None, "n": 3}},
    "pro":  {"X": {"exposure_rate": 0.0, "avg_rank": None, "avg_recommend": None, "n": 3}},
}
w3 = blend.combine(bp3, PLATFORMS)["X"]
assert w3["avg_rank"] is None and w3["avg_recommend"] is None, w3
assert w3["exposure_rate"] == 0.0 and w3["n"] == 6, w3

# ── 4) 某平台整个缺该主体：exposure 也对持有平台重归一 ──
bp4 = {
    "free": {"Y": {"exposure_rate": 0.5, "avg_rank": 2.0, "avg_recommend": None, "n": 2}},
    "pro":  {},
}
w4 = blend.combine(bp4, PLATFORMS)["Y"]
assert w4["exposure_rate"] == 0.5 and close(w4["avg_rank"], 2.0), w4
assert w4["n"] == 2, w4

# ── 5) by_tier：6 题小集合（L1×1 / L2×2 / L3×1 / L4×2）分层正确 ──
SUBJECTS = {"青禾思维": ["青禾思维", "青禾"], "白鲸英语": ["白鲸英语"]}  # 首键=目标品牌
QUESTIONS = [
    {"id": "q1", "tier": "L1"}, {"id": "q2", "tier": "L2"}, {"id": "q3", "tier": "L2"},
    {"id": "q4", "tier": "L3"}, {"id": "q5", "tier": "L4"}, {"id": "q6", "tier": "L4"},
]


def resp(qid, tag, order):
    return {"id": f"{qid}-{tag}-1", "question_id": qid, "platform_tag": tag,
            "brand_order": order}


RESPONSES = [
    resp("q1", "free", ["青禾思维"]),            resp("q1", "pro", []),
    resp("q2", "free", ["青禾思维", "白鲸英语"]), resp("q2", "pro", ["白鲸英语", "青禾思维"]),
    resp("q3", "free", ["白鲸英语"]),            resp("q3", "pro", ["青禾思维"]),
    resp("q4", "free", ["青禾思维"]),            resp("q4", "pro", ["青禾思维"]),
    resp("q5", "free", ["青禾思维"]),            resp("q5", "pro", ["青禾思维"]),
    resp("q6", "free", ["青禾思维", "白鲸英语"]), resp("q6", "pro", ["青禾思维"]),
]
SCORES = [  # 只属于目标品牌；q3/q2-pro 等未评，验证 aggregate 只认关联得上的
    {"response_id": "q1-free-1", "recommend_value": 0.7},
    {"response_id": "q2-free-1", "recommend_value": 0.8},
    {"response_id": "q4-free-1", "recommend_value": 0.6},
    {"response_id": "q4-pro-1", "recommend_value": 0.8},
    {"response_id": "q5-free-1", "recommend_value": 0.9},
    {"response_id": "q5-pro-1", "recommend_value": 0.5},
    {"response_id": "q6-free-1", "recommend_value": 0.9},
    {"response_id": "q6-pro-1", "recommend_value": 0.7},
]

tiers = blend.by_tier(QUESTIONS, RESPONSES, SCORES, SUBJECTS, PLATFORMS)
assert list(tiers) == ["L1", "L2", "L3", "L4"], list(tiers)

# L1：free 提及(1.0/rank1/rec0.7)，pro 未提及(0.0/None/None) → rank/rec 重归一到 free
t1 = tiers["L1"]["青禾思维"]
assert t1["exposure_rate"] == 0.6, t1                     # 0.6*1.0 + 0.4*0.0
assert close(t1["avg_rank"], 1.0) and close(t1["avg_recommend"], 0.7), t1
assert t1["n"] == 2, t1

# L2：青禾 free(er0.5, rank1.0, rec0.8, n2) + pro(er1.0, rank1.5, rec None)
t2 = tiers["L2"]["青禾思维"]
assert t2["exposure_rate"] == 0.7, t2                     # 0.6*0.5 + 0.4*1.0
assert close(t2["avg_rank"], 0.6 * 1.0 + 0.4 * 1.5), t2   # 1.2
assert close(t2["avg_recommend"], 0.8), t2                # pro 无评分 → 重归一
assert t2["n"] == 4, t2
# L2 竞品：白鲸 free(er1.0, rank1.5) + pro(er0.5, rank1.0)；无评分 → None
c2 = tiers["L2"]["白鲸英语"]
assert c2["exposure_rate"] == 0.8, c2                     # 0.6*1.0 + 0.4*0.5
assert close(c2["avg_rank"], 0.6 * 1.5 + 0.4 * 1.0), c2   # 1.3
assert c2["avg_recommend"] is None and c2["n"] == 4, c2

# L3：双平台都提及且都有评分
t3 = tiers["L3"]["青禾思维"]
assert t3["exposure_rate"] == 1.0 and close(t3["avg_rank"], 1.0), t3
assert close(t3["avg_recommend"], 0.6 * 0.6 + 0.4 * 0.8), t3  # 0.68
assert t3["n"] == 2, t3

# L4：青禾 free(rec (0.9+0.9)/2=0.9) + pro(rec (0.5+0.7)/2=0.6)
t4 = tiers["L4"]["青禾思维"]
assert t4["exposure_rate"] == 1.0 and close(t4["avg_rank"], 1.0), t4
assert close(t4["avg_recommend"], 0.6 * 0.9 + 0.4 * 0.6), t4  # 0.78
assert t4["n"] == 4, t4
# L4 白鲸只在 free/q6 露出：er = 0.6*0.5 + 0.4*0.0 = 0.3；rank 重归一到 free 的 2.0
c4 = tiers["L4"]["白鲸英语"]
assert c4["exposure_rate"] == 0.3 and close(c4["avg_rank"], 2.0), c4

print("blend OK")
