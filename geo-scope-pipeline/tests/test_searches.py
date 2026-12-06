#!/usr/bin/env python3
"""v2.2 检索行为：web_search_call 提取、分号拆词、触发率/品牌命中/高频词聚合；
异形 provider_response 容错（拿不到当没搜，绝不抛）；自然/点名语境正确分流。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from geo import searches  # noqa: E402

# 1) extract_calls：标准 /responses 形状
pr = {"output": [
    {"type": "web_search_call", "action": {"query": "5岁英语启蒙;白鲸英语 怎么样", "type": "search"},
     "status": "completed"},
    {"type": "message", "content": []},
]}
calls = searches.extract_calls(pr)
assert len(calls) == 1 and calls[0]["query"] == "5岁英语启蒙;白鲸英语 怎么样"
assert calls[0]["status"] == "completed"

# 2) 异形输入一律空列表，绝不抛
for bad in (None, "str", 123, {}, {"output": None}, {"output": "x"},
            {"output": [{"type": "web_search_call"}]},
            {"output": [{"type": "web_search_call", "action": "notdict"}]},
            {"output": [{"type": "web_search_call", "action": {"query": "  "}}]}):
    assert searches.extract_calls(bad) == [], "异形输入必须返回空: {}".format(bad)

# 3) split_queries：中英文分号都拆、去空白
assert searches.split_queries("a;b；c ; ") == ["a", "b", "c"]
assert searches.split_queries("") == []
assert searches.split_queries("单条") == ["单条"]

# 4) analyze：触发率、品牌命中按自然/点名分流、高频词、样例上限
questions = [{"id": "q001", "tier": "L2"}, {"id": "q002", "tier": "L4"}]
all_brands = {"青禾思维": ["青禾思维", "青禾英语"], "白鲸英语": []}
platforms = [{"tag": "p1", "weight": 0.6}, {"tag": "p2", "weight": 0.4}]

def rec(qid, queries):
    out = [{"type": "web_search_call", "action": {"query": q}, "status": "completed"}
           for q in queries]
    return {"question_id": qid, "provider_response": {"output": out}}

records = {
    "p1": [rec("q001", ["少儿英语 推荐;白鲸英语 青禾英语 对比"]), rec("q002", [])],
    "p2": [rec("q001", []), rec("q002", ["青禾英语 口碑"])],
}
sb = searches.analyze(records, questions, all_brands, platforms)
p1 = sb["by_platform"]["p1"]
assert p1["n_records"] == 2 and p1["n_with_search"] == 1 and p1["trigger_rate"] == 0.5
assert p1["n_calls"] == 1 and p1["n_queries"] == 2, "分号拆分后应计 2 条检索词"
assert sb["by_platform"]["p2"]["n_queries"] == 1
# 品牌命中：青禾在 L2 检索词命中 1 次（自然）、L4 命中 1 次；白鲸自然 1 次
assert sb["brand_in_queries"]["青禾思维"] == {"natural": 1, "l4": 1}
assert sb["brand_in_queries"]["白鲸英语"] == {"natural": 1, "l4": 0}
# 自然语境样例带全溯源字段
s0 = sb["natural_brand_query_samples"][0]
for k in ("query", "brand", "platform_tag", "question_id", "tier"):
    assert k in s0, "样例缺字段: " + k
assert all(s["tier"] != "L4" for s in sb["natural_brand_query_samples"]), "样例只收自然语境"
# 高频词：出现 >=2 次才入榜
terms = {t["term"]: t["count"] for t in sb["top_terms"]}
assert terms.get("青禾英语") == 2, terms

# 5) 空输入不崩
empty = searches.analyze({}, [], {}, [])
assert empty["by_platform"] == {} and empty["top_terms"] == []

print("searches v2.2 OK")
