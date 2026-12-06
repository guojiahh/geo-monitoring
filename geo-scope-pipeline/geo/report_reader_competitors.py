"""Verify a same-batch expansion of the measured competitor set before reading its results."""
from collections import Counter
import hashlib
import json
import math

from . import blend, metrics
from .report_board import _score
from .report_reader_contract import NATURAL_TIERS


def _match(field, supplied, actual):
    if actual is None:
        matches = supplied is None
    elif type(actual) is int:
        matches = type(supplied) is int and supplied == actual
    else:
        matches = type(supplied) in (int, float) and math.isclose(supplied, actual, abs_tol=0.000051)
    if not matches:
        raise ValueError(f"扩展竞品复核的 {field} 与本批原答或评分不符")


def _rates(answers, brand, platforms):
    ns, mentions, firsts = Counter(), Counter(), Counter()
    for answer in answers:
        pid, order = answer["platform_tag"], answer["brand_order"]
        ns[pid] += 1
        mentions[pid] += brand in order
        firsts[pid] += order[:1] == [brand]
    total_w = sum(p.get("weight", 0) for p in platforms)
    weights = {p["tag"]: p.get("weight", 0) / total_w if total_w else 1 / len(platforms) for p in platforms}

    def pct(counts):
        return 100 * sum(weights[pid] * counts[pid] / n for pid, n in ns.items())

    return dict(mention_count=sum(mentions.values()), first_count=sum(firsts.values()),
                mention_pct=pct(mentions), first_pct=pct(firsts))


def expand_results(results, review, source_digest=None):
    """Validate archived expanded brand orders, scores and exposure. Return a new natural view."""
    if not isinstance(review, dict):
        raise ValueError("扩展竞品复核必须为 JSON 对象")
    if source_digest is None:
        # Direct dictionary calls can use the pipeline's standard persisted serialization.
        source_digest = hashlib.sha256(json.dumps(results, ensure_ascii=False, indent=1).encode()).hexdigest()
    if review.get("source_sha256") != source_digest:
        raise ValueError("扩展竞品复核的 source_sha256 与本次传入的 results.json 不符")
    focus = results["meta"]["brand"]
    original = {focus, *results.get("competitors", [])}
    aliases = review.get("aliases")
    if not isinstance(aliases, dict) or not original < set(aliases) or not all(
            isinstance(b, str) and b.strip() and isinstance(values, list)
            and all(isinstance(a, str) and a.strip() for a in values) for b, values in aliases.items()):
        raise ValueError("扩展竞品复核须包含全部原有品牌、新增品牌及其识别别名")
    rows = review.get("rows")
    if not isinstance(rows, list) or not all(isinstance(r, dict) and isinstance(r.get("brand"), str) for r in rows):
        raise ValueError("扩展竞品复核缺少逐品牌结果")
    row_by_name = {r.get("brand"): r for r in rows}
    if len(row_by_name) != len(rows) or row_by_name.keys() != aliases.keys() or review.get("focus") != row_by_name[focus]:
        raise ValueError("扩展竞品复核的榜单、主体和别名清单不一致")

    questions = [dict(q, tier=q.get("tier") or "L2") for q in results["questions"]
                 if (q.get("tier") or "L2") in NATURAL_TIERS]
    qids = {q["id"] for q in questions}
    raw = [r for r in results["responses"] if r["question_id"] in qids]
    orders = review.get("by_response")
    if not raw or not isinstance(orders, dict) or len(raw) != len(orders) or set(orders) != {r["id"] for r in raw}:
        raise ValueError("扩展竞品复核需逐一覆盖本批全部自然回答")
    expanded = []
    for answer in raw:
        detection = metrics.mention_and_rank(answer["answer_text"], aliases[focus] + [focus], aliases)
        order = detection["brand_order"]
        if (orders[answer["id"]] != order
                or [b for b in order if b in original] != answer.get("brand_order")
                or detection["mentioned"] != answer.get("mentioned")):
            raise ValueError(f"扩展竞品顺序、原受测范围或主体提及与原答不符：{answer['id']}")
        expanded.append({**answer, **detection})

    old_metrics = results.get("metrics") or {}
    old_outcomes = (old_metrics.get("outcomes") or {}).get("natural") or {}
    platforms = results["meta"]["platforms"]
    natural = blend.natural(questions, expanded, {}, aliases, platforms, (old_metrics.get("natural") or {}).get("tier_weights"))
    outcome_rows = {}
    ranking_keys = {}
    for brand, row in row_by_name.items():
        observed = _rates(expanded, brand, platforms)
        if brand not in original and not observed["mention_count"]:
            raise ValueError(f"新增竞品须在本批自然回答中出现：{brand}")
        if "added" in row and row["added"] is not (brand not in original):
            raise ValueError(f"新增标记与本批原受测品牌名单不符：{brand}")
        for key, value in observed.items():
            _match(f"{brand} / {key}", row.get(key), value)
        eff, missing = row.get("effective_count"), row.get("unscored_count")
        if not (type(eff) is int and type(missing) is int and min(eff, missing) >= 0
                and eff + missing <= observed["mention_count"]):
            raise ValueError(f"扩展竞品复核的推荐与未评计数超出该品牌实际提及数：{brand}")
        if brand in old_outcomes:
            _match(f"{brand} / 原评分有效推荐数", eff, old_outcomes[brand]["提及·推荐"])
            _match(f"{brand} / 原评分未评数", missing, old_outcomes[brand]["提及·未评"])
        eff_fraction = eff / len(expanded)
        measured = natural["weighted"][brand]
        _match(f"{brand} / effective_pct", row.get("effective_pct"), 100 * eff_fraction)
        _match(f"{brand} / avg_position", row.get("avg_position"), measured["avg_rank"])
        score = _score(measured, eff_fraction)[0]
        _match(f"{brand} / score", row.get("score"), score)
        ranking_keys[brand] = (-score, -round(observed["mention_pct"], 1))
        outcome_rows[brand] = {"n": len(expanded), "提及·推荐": eff, "提及·未评": missing,
                               "未露出": len(expanded) - observed["mention_count"],
                               "提及·未推荐": observed["mention_count"] - eff - missing}
    roster = [focus] + [brand for brand in aliases if brand != focus]
    ranking = sorted(roster, key=ranking_keys.__getitem__)
    for i, brand in enumerate(ranking, 1):
        _match(f"{brand} / rank", row_by_name[brand].get("rank"), i)

    covered = [r for r in expanded if r["brand_order"]]
    coverage = {"answer_count": len(covered), "question_count": len({r["question_id"] for r in covered})}
    if "coverage" in review and coverage != review["coverage"]:
        raise ValueError("扩展竞品复核的合计覆盖与本批不符")
    if "categories" in review:
        groups = {q["id"]: q.get("track") or q.get("persona") or "未分组" for q in questions}
        supplied = review["categories"]
        if (not isinstance(supplied, list) or not all(isinstance(c, dict) for c in supplied)
                or len(supplied) != len(set(groups.values())) or {c.get("name") for c in supplied} != set(groups.values())):
            raise ValueError("扩展竞品复核的词组与本批自然题不一致")
        for group in supplied:
            rates = _rates([r for r in expanded if groups[r["question_id"]] == group["name"]], focus, platforms)
            for key in ("mention_pct", "first_pct"):
                _match(f"{group['name']} / {key}", group.get(key), rates[key])
    revised = {r["id"]: r for r in expanded}
    projected = dict(results, competitors=roster[1:],
                     responses=[revised.get(r["id"], r) for r in results["responses"]],
                     metrics={**old_metrics, "natural": natural,
                              "outcomes": {**(old_metrics.get("outcomes") or {}), "natural": outcome_rows}})
    summary = dict(original_count=len(original), expanded_count=len(roster), added=[b for b in roster if b not in original],
                   covered_questions=coverage["question_count"], covered_answers=coverage["answer_count"],
                   selection=review.get("selection") or "")
    if not isinstance(summary["selection"], str):
        raise ValueError("扩展竞品范围说明须为文字")
    if "examples" in review:
        examples = review["examples"]
        if not isinstance(examples, dict) or set(examples) != set(summary["added"]):
            raise ValueError("扩展竞品须为每个新增品牌提供一条典型原答")
        summary["examples"] = {}
        for brand, item in examples.items():
            rid = item.get("response_id") if isinstance(item, dict) else None
            response = revised.get(rid) if isinstance(rid, str) else None
            quote = item.get("quote") if isinstance(item, dict) else None
            if (not response or brand not in response["brand_order"] or not isinstance(quote, str) or not quote.strip()
                    or quote not in response["answer_text"]
                    or not any(alias.casefold() in quote.casefold() for alias in aliases[brand] + [brand])):
                raise ValueError(f"扩展竞品原答举例须含该品牌的可核对摘录：{brand}")
            summary["examples"][brand] = {k: response[k] for k in ("question_id", "platform_tag")}
    return projected, summary
