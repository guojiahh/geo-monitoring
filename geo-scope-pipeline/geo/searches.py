#!/usr/bin/env python3
"""检索行为分析：豆包在回答测试问题时**实际发起的 web_search 检索词**。

数据来源：data/raw/<tag>/*.json 的 provider_response.output 中 type=web_search_call
的条目（/responses 接口原样落盘，采集时已留全量，本模块纯离线重算、零网络）。

分析视角（v2.2，对标"检索调用记录"并往前走一步）：
- 触发率：各平台有多少回答真的联网搜了（未触发=纯模型记忆作答）；
- 检索词层品牌心智：自然语境（L1–L3）下模型主动把哪些品牌写进检索词——
  比"回答里提没提"更上游的心智信号（搜谁 → 读谁 → 说谁）；
- 战场词表：检索词按空白切段后的高频词，即品牌需要赢下的真实搜索面。

零依赖 stdlib；对任意形状的 provider_response 容错（拿不到就当没搜）。
"""
import re

_QUERY_SEPS = (";", "；")


def extract_calls(provider_response):
    """provider_response → [{"query": str, "status": str}]。任何异形输入返回 []。"""
    out = []
    if not isinstance(provider_response, dict):
        return out
    for item in provider_response.get("output") or []:
        if not isinstance(item, dict) or item.get("type") != "web_search_call":
            continue
        action = item.get("action")
        query = action.get("query") if isinstance(action, dict) else None
        if isinstance(query, str) and query.strip():
            out.append({"query": query.strip(),
                        "status": str(item.get("status") or "")})
    # 新版 Kimi 独立 REST 搜索是客户端执行；只读实际保存的响应证据。
    for item in provider_response.get("moonshot_search_trace") or []:
        if not isinstance(item, dict):
            continue
        query = item.get("query")
        response = item.get("response")
        if (isinstance(query, str) and query.strip()
                and item.get("status") == "completed"
                and isinstance(response, dict)
                and isinstance(response.get("search_results"), list)):
            out.append({"query": query.strip(), "status": "completed"})
    return out


# 检索词词频榜的停用词。不去掉的话「2026」「推荐」「品牌」这类词会挤进词频榜前列——
# 年份是模型给检索词加的时效后缀（另有专门统计「自己加了年份」的比例，不在这里丢），
# 虚词是问句骨架，都不是主题词。榜单要回答的是「AI 在搜什么话题」，不是「AI 用了哪些字」。
_YEAR_RE = re.compile(r"^(19|20)\d\d([-–~至](19|20)?\d\d)?(年|款|新款|最新)?$")
_STOP_TERMS = {
    "推荐", "品牌", "最新", "哪个好", "哪家好", "哪个", "哪家", "怎么样", "好不好", "怎么选",
    "排行", "排行榜", "排名", "对比", "测评", "评测", "口碑", "十大", "前十", "盘点", "选购",
    "值得买", "性价比", "推荐品牌", "品牌推荐", "有哪些", "什么牌子", "牌子", "款", "新款",
    "官网", "价格", "多少钱", "真实", "评价", "怎么", "如何", "什么", "一下", "以及", "和",
    "the", "best", "top", "vs", "review", "reviews",
}


def _is_noise_term(term):
    t = term.strip().strip("「」『』\"'()（）[]【】,，。;；:：!?！？").casefold()
    if not t or len(t) < 2:
        return True
    if _YEAR_RE.match(t):
        return True
    if t in _STOP_TERMS:
        return True
    if t.isdigit():
        return True
    return False


def split_queries(query):
    """一次检索调用可携带分号分隔的多条子检索词 → 拆成列表（去空白）。"""
    parts = [str(query or "")]
    for sep in _QUERY_SEPS:
        parts = [seg for p in parts for seg in p.split(sep)]
    return [p.strip() for p in parts if p.strip()]


def _brand_hit(text_cf, aliases):
    return any(a for a in aliases if a and a in text_cf)


def analyze(records_by_tag, questions, all_brands, platforms):
    """→ search_behavior dict（契约见 fixtures/results.sample.json）。

    records_by_tag: collect.run 的返回（record 含 provider_response）；
    all_brands: {品牌名: [别名]}；platforms: config["platforms"]。
    """
    tier_of = {}
    for q in questions or []:
        if isinstance(q, dict) and q.get("id"):
            tier_of[q["id"]] = str(q.get("tier") or "").strip()

    alias_cf = {}
    for name, als in (all_brands or {}).items():
        alias_cf[name] = [str(a).strip().casefold()
                          for a in list(als or []) + [name] if str(a).strip()]

    by_platform = {}
    brand_in_queries = {name: {"natural": 0, "l4": 0} for name in alias_cf}
    samples = []
    term_count = {}

    for p in platforms or []:
        tag = p.get("tag")
        recs = (records_by_tag or {}).get(tag) or []
        n_with, n_calls, n_queries = 0, 0, 0
        for rec in recs:
            if not isinstance(rec, dict):
                continue
            calls = extract_calls(rec.get("provider_response"))
            if calls:
                n_with += 1
            n_calls += len(calls)
            qid = rec.get("question_id")
            tier = tier_of.get(qid, "")
            natural = bool(tier) and tier != "L4"
            for c in calls:
                for sub in split_queries(c["query"]):
                    n_queries += 1
                    sub_cf = sub.casefold()
                    for term in sub.split():
                        if len(term) >= 2 and not _is_noise_term(term):
                            term_count[term] = term_count.get(term, 0) + 1
                    for name, als in alias_cf.items():
                        if _brand_hit(sub_cf, als):
                            key = "natural" if natural else "l4"
                            brand_in_queries[name][key] += 1
                            if natural and len(samples) < 20:
                                samples.append({"query": sub, "brand": name,
                                                "platform_tag": tag,
                                                "question_id": qid, "tier": tier})
        n = len(recs)
        by_platform[tag] = {
            "n_records": n,
            "n_with_search": n_with,
            "trigger_rate": round(n_with / n, 4) if n else 0.0,
            "n_calls": n_calls,
            "n_queries": n_queries,
        }

    top_terms = [{"term": t, "count": c}
                 for t, c in sorted(term_count.items(), key=lambda kv: (-kv[1], kv[0]))
                 if c >= 2][:30]
    return {
        "by_platform": by_platform,
        "brand_in_queries": brand_in_queries,
        "natural_brand_query_samples": samples,
        "top_terms": top_terms,
    }
