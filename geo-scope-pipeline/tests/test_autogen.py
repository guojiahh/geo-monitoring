#!/usr/bin/env python3
"""v3.0.1 自动出题（rio 事故补课）：JSON 提取容错、装载器契约守卫、
机械闸复核集成、注入 ask 零网络全流程冒烟、降级链逐级尝试。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geo import autogen, research as research_mod  # noqa: E402

# 1) JSON 提取容错
assert autogen._extract_json('x```json\n{"a": 1}\n```y') == {"a": 1}
assert autogen._extract_json('前缀[{"id":"q1"}]后缀', want_list=True) == [{"id": "q1"}]
assert autogen._extract_json('{"s": "带\n裸换行"}') == {"s": "带\n裸换行"}
try:
    autogen._extract_json("no json here")
    raise AssertionError("应抛 ValueError")
except ValueError:
    pass

# 2) 注入 ask 的全流程冒烟：调研守卫 + 出题 + 机械闸 + 校验
FAKE_RESEARCH = {
    "brand": "某酒", "brand_traits": ["预调酒", "轻醺系列"],
    "summary": "预调鸡尾酒品类",
    "competitors": [
        {"name": "冰锐饮", "aliases": [], "reason": "", "traits": []},  # 触发守卫补齐
        {"name": "火车头", "aliases": ["火车头苏打酒"], "traits": ["苏打酒"]},
        {"name": "海风和乐", "aliases": ["和乐"], "traits": ["日系"]},
        {"name": "一刻钟", "aliases": ["一刻钟气泡酒"], "traits": ["气泡酒"]},
    ],
    "personas": [{"name": "居家轻醺青年", "description": "x", "concerns": []},  # 触发守卫
                 {"name": "聚会组织者", "description": "y", "concerns": ["怕太烈", "价格"]},
                 {"name": "送礼选购者", "description": "z", "concerns": ["口味不踩雷"]},
                 {"name": "健身减脂党", "description": "w", "concerns": ["热量"]}],
}
_TEXTS = {  # 每层 配额+2 道、题面各不相同（否则查重闸会正当防卫）
    "L1": ["下班回家想放松一下又不想喝醉，有什么轻松的选择", "一个人住周五晚上想小小庆祝下怎么安排",
           "追剧的时候想配点有仪式感的饮品有推荐吗", "夏天晚上阳台乘凉喝点什么舒服"],
    "L2": ["低度预调酒哪个牌子口感好一点", "果味鸡尾酒罐装的有什么值得买", "轻醺类的酒饮适合女生的有哪些",
           "便利店能买到的预调酒哪种好喝", "聚会带什么低度酒不容易出错", "预调鸡尾酒甜度低一点的有推荐吗"],
    "L3": ["酒量很差喝一点就脸红，聚会想参与举杯选什么合适", "怕第二天上班头疼，晚上想喝点轻的有什么选",
           "减肥期间想喝酒又怕热量高，有低卡的选择吗", "家里长辈不让喝烈酒，节日餐桌上想喝点带气氛的",
           "第一次买酒送闺蜜，不知道口味怎么选不踩雷", "露营想带酒但不能带玻璃瓶，有什么方便的"],
    "L4": ["某酒的轻醺系列喝起来怎么样，值得回购吗", "某酒和冰锐饮比哪个更好喝",
           "某酒劲爽是不是真的容易上头", "第一次买某酒选什么口味比较稳"],
}
def fake_questions(total, quota):
    out, i = [], 0
    for tier, n in quota.items():
        for k in range(n + 2):
            i += 1
            base = {"id": f"c{i:03d}", "tier": tier, "text": _TEXTS[tier][k],
                    "kind": "brand" if tier == "L4" else "category",
                    "persona": "聚会组织者", "intent": "品牌口碑求证" if tier == "L4" else "选购推荐"}
            if tier == "L3":
                base["source_concern"] = "怕太烈"
            out.append(base)
    return out

QUOTA = {"L1": 2, "L2": 4, "L3": 4, "L4": 2}
calls = {"n": 0, "search_flags": []}
def fake_ask(prompt, want_list=False, use_search=False):
    calls["n"] += 1
    calls["search_flags"].append(use_search)
    if not want_list:
        return dict(FAKE_RESEARCH)
    return fake_questions(sum(QUOTA.values()), QUOTA)

research, questions, plog = autogen.generate(
    "某酒", industry="预调鸡尾酒", quota=QUOTA, ask=fake_ask, log=lambda m: None)

# 调研调用必须开联网、出题不开（rio 事故里联网是虚标）
assert calls["search_flags"][0] is True and calls["search_flags"][1] is False

# 守卫：空 aliases/traits/concerns 被补齐，load_research 契约可过
assert research["competitors"][0]["aliases"] == ["冰锐饮"]
assert research["competitors"][0]["traits"], "traits 守卫失效"
assert research["personas"][0]["concerns"], "concerns 守卫失效"
import json, tempfile, os
with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
    json.dump(research, f, ensure_ascii=False)
research_mod.load_research(f.name)  # 不抛即通过
os.unlink(f.name)

# 机械闸复核：配额精确、编号重排、超生被删
from collections import Counter
tiers = Counter(q["tier"] for q in questions)
assert dict(tiers) == QUOTA, tiers
assert questions[0]["id"] == "q001" and len(plog) > 0

# 3) 降级链：首级抛异常 → 次级接住
seq = {"i": 0}
def flaky_open(req, timeout=None):
    raise TimeoutError("boom")
import geo.llm_client as lc
orig = lc.chat
def chain_chat(plat, msgs, opener=None, timeout=None, retries=None):
    seq["i"] += 1
    if seq["i"] == 1:
        raise RuntimeError("重试3次仍失败: timeout")
    return {"choices": [{"message": {"content": '{"ok": 1}'}}]}
lc.chat = chain_chat
try:
    got = autogen._ask("p", chain=[{"tag": "a", "provider": "zhipu", "model": "m1",
                                    "base_url": "https://x", "api_key_env": "E"},
                                   {"tag": "b", "provider": "zhipu", "model": "m2",
                                    "base_url": "https://x", "api_key_env": "E"}],
                       log=lambda m: None)
    assert got == {"ok": 1} and seq["i"] == 2, "降级链未生效"
finally:
    lc.chat = orig

print("autogen v3.0.1 OK")
