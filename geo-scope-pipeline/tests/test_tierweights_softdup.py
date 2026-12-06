#!/usr/bin/env python3
"""v2.6 层权重递减 + 软区多样性择优：
natural(tier_weights) 数学正确/缺数层重归一/默认路径回归不变；
prune 软区 [0.30,0.60) 仅在层超额时让位、配额宽裕时保留（重复不绝对禁止）。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geo import blend, qbank  # noqa: E402
from geo.qbank import DUP_THRESHOLD, SOFT_DUP_THRESHOLD, _grams, _jaccard  # noqa: E402

# ── natural tier_weights ──
questions = [{"id": "a1", "tier": "L1"}, {"id": "b1", "tier": "L2"},
             {"id": "b2", "tier": "L2"}, {"id": "x", "tier": "L4"}]
responses = [
    {"id": "a1-p-1", "question_id": "a1", "platform_tag": "p",
     "mentioned": False, "position": None, "brand_order": []},
    {"id": "b1-p-1", "question_id": "b1", "platform_tag": "p",
     "mentioned": True, "position": 1, "brand_order": ["青禾"]},
    {"id": "b2-p-1", "question_id": "b2", "platform_tag": "p",
     "mentioned": True, "position": 1, "brand_order": ["青禾"]},
    {"id": "x-p-1", "question_id": "x", "platform_tag": "p",
     "mentioned": True, "position": 1, "brand_order": ["青禾"]},
]
subjects = {"青禾": ["青禾"]}
plats = [{"tag": "p", "weight": 1.0}]

# 1) 默认路径回归：按条数合并 = 2/3
base = blend.natural(questions, responses, {"青禾": []}, subjects, plats)
assert abs(base["weighted"]["青禾"]["exposure_rate"] - 2 / 3) < 1e-3  # aggregate 四位舍入
assert "tier_weights" not in base

# 2) 层加权：L1×0.5(=0%) + L2×0.3(=100%) → (0.5*0+0.3*1)/0.8 = 0.375
tw = blend.natural(questions, responses, {"青禾": []}, subjects, plats,
                   tier_weights={"L1": 0.5, "L2": 0.3, "L3": 0.2})
got = tw["weighted"]["青禾"]["exposure_rate"]
assert abs(got - 0.375) < 1e-9, got  # L3 无题 → 权重重归一到 L1+L2
assert tw["tier_weights"] == {"L1": 0.5, "L2": 0.3, "L3": 0.2}, "公式必须随视图落盘"
assert tw["weighted"]["青禾"]["n"] == 3, "n 仍为回答总条数（样本口径不变）"

# 3) L4 永不参与（n=3 已证：x-p-1 未计入；等权路径 2/3 同证）

# ── prune 软区多样性 ──
def mk(i, text, tier="L2"):
    return {"id": f"q{i:03d}", "text": text, "tier": tier, "kind": "category",
            "persona": f"画像{i}", "intent": "选购推荐"}

t1 = "孩子五岁想学英语启蒙课程该怎么选比较好"
t2 = "孩子五岁想学英语启蒙课程该怎么挑更合适呢"   # 与 t1 软区相似
sim = _jaccard(_grams(t1), _grams(t2))
assert SOFT_DUP_THRESHOLD <= sim < DUP_THRESHOLD, f"测试样本相似度漂移: {sim:.2f}"

diverse = [mk(10, "预算五千给客厅换灯具找谁安装靠谱"),
           mk(11, "老人在家想学用智能手机有什么速成办法"),
           mk(12, "周末想带娃去户外露营需要准备些什么装备")]
research = {"brand_traits": ["占位"], "competitors": [], "personas": []}

# 4) 层超额（配额4、候选5）→ 软区后来者让位，而非删多样题
cands = [mk(1, t1), mk(2, t2)] + diverse
kept, log = qbank.prune(cands, research, {"L2": 4}, brand_words=["某品牌"])
kept_texts = {q["text"] for q in kept}
assert t1 in kept_texts and t2 not in kept_texts, "软区相似的后来者应先让位"
assert all(d["text"] in kept_texts for d in diverse)
assert any(e["gate"] == "soft_duplicate_trim" for e in log)

# 5) 配额宽裕（配额5）→ 软区题保留（不完全避免重复）
kept2, log2 = qbank.prune(cands, research, {"L2": 5}, brand_words=["某品牌"])
assert t2 in {q["text"] for q in kept2}, "配额宽裕时软区题必须保留"
assert not any(e["gate"] == "soft_duplicate_trim" for e in log2)

print("tierweights+softdup v2.6 OK")
