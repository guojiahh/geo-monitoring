#!/usr/bin/env python3
"""W6 汰选闸单测：合成小库逐道验闸——黑名单/品牌词剔除、近重复剔除、L3 溯源剔除、
LLM 闸注入与 llm=None 跳过、配额裁剪画像均衡、prune_log 原因正确；
validate_bank 抓坏库（配额不符/L2 掺卖点词/L4 无品牌词等）。零网络。"""
import copy
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geo.qbank import trait_blacklist, validate_bank, prune, load_bank

RESEARCH = {
    "brand": "甲品牌",
    "brand_traits": ["直播", "小班"],
    "competitors": [
        {"name": "乙家", "traits": ["外教", "1对1"]},
        {"name": "丙家", "traits": ["录播"]},
    ],
}

# ── 1) trait_blacklist：本品牌 ∪ 全体竞品 ──
BL = trait_blacklist(RESEARCH)
assert BL == {"直播", "小班", "外教", "1对1", "录播"}, BL
assert trait_blacklist({"brand_traits": [" 直播 ", ""]}) == {"直播"}


def q(qid, text, tier, persona, **kw):
    d = {"id": qid, "text": text, "tier": tier, "persona": persona, "intent": "测试"}
    d.update(kw)
    return d


QUOTA = {"L1": 1, "L2": 2, "L3": 1, "L4": 1}
CANDS = [
    q("c1", "孩子不敢开口说英语怎么办", "L1", "甲妈"),
    q("c2", "少儿英语外教课哪家好", "L2", "甲妈"),                # ① 黑名单「外教」
    q("c3", "甲品牌之外的少儿英语课有推荐吗", "L2", "乙妈"),       # ① 品牌词(L2 禁入)
    q("c4", "少儿英语网课有哪些推荐", "L2", "乙妈"),
    q("c5", "少儿英语网课有哪些推荐呀", "L2", "丙妈"),             # ② 近重复(与 c4)
    q("c6", "儿童英语启蒙课程怎么选", "L2", "丙妈"),
    q("c7", "孩子学英语坚持不下去，选什么课", "L2", "丙妈"),        # ④ 配额裁剪(丙妈占比最多)
    q("c8", "预算一年一万以内选什么英语课", "L3", "乙妈",
      source_concern="预算一年一万以内"),
    q("c9", "想找进度快的英语课", "L3", "甲妈"),                   # ③ L3 缺 source_concern
    q("c10", "甲品牌的英语课怎么样，值得报吗", "L4", "乙妈"),
    q("c11", "甲品牌和乙家哪个好", "L4", "甲妈"),                  # ④ L4 超额裁剪
]

# ── 2) prune 全闸真跑（llm=None：跳过 LLM 闸） ──
kept, log = prune(CANDS, RESEARCH, QUOTA, brand_words=("甲品牌",), llm=None)
assert [x["id"] for x in kept] == ["c1", "c4", "c6", "c8", "c10"], [x["id"] for x in kept]

by_id = {e["id"]: e for e in log}
assert set(by_id) == {"c2", "c3", "c5", "c7", "c9", "c11"}, sorted(by_id)
for e in log:  # 每条日志必带 id/text/reason
    assert e["id"] and e["text"] and e["reason"], e

assert by_id["c2"]["gate"] == "blacklist" and "外教" in by_id["c2"]["reason"]
assert by_id["c3"]["gate"] == "brand_word" and "甲品牌" in by_id["c3"]["reason"]
assert by_id["c5"]["gate"] == "near_duplicate" and "c4" in by_id["c5"]["reason"]
assert by_id["c9"]["gate"] == "missing_source_concern"
assert by_id["c7"]["gate"] == "quota_trim" and "丙妈" in by_id["c7"]["reason"]
assert by_id["c11"]["gate"] == "quota_trim"
# 近重复保留先出现者；裁剪后画像覆盖均衡（L2 剩两个不同画像）
assert {x["persona"] for x in kept if x["tier"] == "L2"} == {"乙妈", "丙妈"}
# 汰选后的库过 validate_bank 零错误
assert validate_bank(kept, QUOTA, BL, ("甲品牌",)) == []

# ── 3) LLM 引导性闸：llm=None 跳过；注入后只审 L1~L3 ──
LEADING = "能看回放的英语网课有推荐吗"
CANDS2 = [
    q("d1", "少儿英语网课有哪些推荐", "L2", "p1"),
    q("d2", LEADING, "L2", "p2"),
    q("d3", "甲品牌英语课的回放功能好用吗", "L4", "p3"),
]
kept2, log2 = prune(CANDS2, RESEARCH, {"L2": 2, "L4": 1},
                    brand_words=("甲品牌",), llm=None)
assert [x["id"] for x in kept2] == ["d1", "d2", "d3"] and log2 == []

calls = []


def fake_llm(prompt):
    calls.append(prompt)
    if LEADING in prompt:
        return json.dumps({"leading": True, "reason": "回放是特定授课形态卖点"},
                          ensure_ascii=False)
    return '{"leading": false}'


kept3, log3 = prune(CANDS2, RESEARCH, {"L2": 2, "L4": 1},
                    brand_words=("甲品牌",), llm=fake_llm)
assert [x["id"] for x in kept3] == ["d1", "d3"], [x["id"] for x in kept3]
assert log3[0]["id"] == "d2" and log3[0]["gate"] == "llm_leading"
assert "回放" in log3[0]["reason"]
assert len(calls) == 2, "LLM 闸只审 L1~L3，L4 不送审"
assert all("甲品牌英语课的回放功能好用吗" not in p for p in calls)
# 分数型响应也认：leading_score ≥ 0.6 判引导
kept4, log4 = prune(CANDS2, RESEARCH, {"L2": 2, "L4": 1}, brand_words=("甲品牌",),
                    llm=lambda p: '{"leading_score": 0.9}')
assert [x["id"] for x in kept4] == ["d3"] and len(log4) == 2
# 不可解析的响应默认放行（机械闸兜底）
kept5, log5 = prune(CANDS2, RESEARCH, {"L2": 2, "L4": 1}, brand_words=("甲品牌",),
                    llm=lambda p: "说不清")
assert [x["id"] for x in kept5] == ["d1", "d2", "d3"] and log5 == []

# ── 4) 配额裁剪的画像均衡：超额从占比最多画像删，尽量多覆盖画像 ──
CANDS3 = [
    q("e1", "孩子几岁学英语合适", "L1", "P甲"),
    q("e2", "孩子不爱开口说英语怎么办", "L1", "P甲"),
    q("e3", "英语启蒙先学什么", "L1", "P甲"),
    q("e4", "孩子背单词总记不住咋办", "L1", "P乙"),
]
kept6, log6 = prune(CANDS3, RESEARCH, {"L1": 2}, brand_words=("甲品牌",), llm=None)
assert [x["id"] for x in kept6] == ["e1", "e4"], [x["id"] for x in kept6]
assert {x["persona"] for x in kept6} == {"P甲", "P乙"}, "裁剪必须保住画像覆盖"
assert all(e["gate"] == "quota_trim" and "P甲" in e["reason"] for e in log6)

# ── 5) validate_bank 抓坏库 ──
GOOD = [copy.deepcopy(x) for x in kept]  # c1(L1) c4(L2) c6(L2) c8(L3) c10(L4)


def errs_of(mutate):
    bad = copy.deepcopy(GOOD)
    mutate(bad)
    return validate_bank(bad, QUOTA, BL, ("甲品牌",))


assert validate_bank(GOOD, QUOTA, BL, ("甲品牌",)) == []

e = errs_of(lambda b: b.pop(1))                       # 配额不符
assert any("配额不符" in m for m in e), e
e = errs_of(lambda b: b[1].__setitem__("text", b[1]["text"] + "，最好是小班"))
assert any("卖点词「小班」" in m for m in e), e        # L2 掺卖点词
e = errs_of(lambda b: b[2].__setitem__("text", "甲品牌之外，" + b[2]["text"]))
assert any("品牌词「甲品牌」" in m for m in e), e      # L1~L3 掺品牌词
e = errs_of(lambda b: b[4].__setitem__("text", "这家的英语课怎么样"))
assert any("L4" in m and "品牌" in m for m in e), e    # L4 无品牌词
e = errs_of(lambda b: b[1].__setitem__("id", b[0]["id"]))
assert any("id 重复" in m for m in e), e
e = errs_of(lambda b: b[1].__setitem__("text", b[2]["text"]))
assert any("text 有重复" in m for m in e), e
e = errs_of(lambda b: b[0].__setitem__("persona", "  "))
assert any("persona 为空" in m for m in e), e
e = errs_of(lambda b: b[3].__setitem__("source_concern", ""))
assert any("source_concern" in m for m in e), e
e = errs_of(lambda b: b[0].__setitem__("tier", "L9"))
assert any("tier 非法" in m for m in e), e

# ── 6) load_bank ──
with tempfile.TemporaryDirectory() as td:
    p = Path(td) / "bank.json"
    p.write_text(json.dumps(GOOD, ensure_ascii=False), encoding="utf-8")
    assert load_bank(p) == GOOD
    p2 = Path(td) / "bad.json"
    p2.write_text("{}", encoding="utf-8")
    try:
        load_bank(p2)
        raise AssertionError("顶层非数组应抛 ValueError")
    except ValueError:
        pass

print("qbank OK")
