"""Versioned content contract for the reusable brand reader (no scoring changes)."""
from __future__ import annotations

import copy
import math
from collections import defaultdict
from fractions import Fraction

NATURAL_TIERS = {"L1", "L2", "L3"}
STANDARD_NOTE = (
    "目标按产品化服务标准：当前提及率低于50%时目标60%，"
    "50%至不足70%时目标85%，70%至不足90%时目标90%，"
    "90%及以上维持90%以上。分档使用未舍入的自然提及率，目标不计入实测指标。"
)


def standard_target(rate_percent: float) -> int | str:
    if isinstance(rate_percent, bool) or not isinstance(rate_percent, (int, float)):
        raise ValueError("目标分档需要0—100之间的实测百分比")
    if not math.isfinite(rate_percent) or not 0 <= rate_percent <= 100:
        raise ValueError("目标分档需要0—100之间的实测百分比")
    if rate_percent >= 90:
        return "维持90%以上"
    if rate_percent >= 70:
        return 90
    if rate_percent >= 50:
        return 85
    return 60


def category_rates(results: dict) -> dict[str, float]:
    """Same natural counts/normalized platform weighting as reader; no rounding."""
    focus = results["meta"]["brand"]
    platforms = results["meta"].get("platforms") or []
    total = sum(Fraction(str(p.get("weight") or 0)) for p in platforms)
    if not platforms:
        raise ValueError("阅读版需要本批平台信息")
    weights = {p["tag"]: Fraction(str(p.get("weight") or 0)) / total if total else Fraction(1, len(platforms))
               for p in platforms}
    categories = {
        q["id"]: q.get("track") or q.get("persona") or "未分组"
        for q in results.get("questions") or []
        if (q.get("tier") or "L2") in NATURAL_TIERS
    }
    cells = defaultdict(lambda: [0, 0])
    for response in results.get("responses") or []:
        qid, pid = response["question_id"], response["platform_tag"]
        if qid not in categories or pid not in weights:
            continue
        cell = cells[categories[qid], pid]
        cell[0] += 1
        cell[1] += focus in (response.get("brand_order") or [])
    return {
        group: min(100.0, max(0.0, float(100 * sum(
            weight * cells[group, pid][1] / cells[group, pid][0]
            for pid, weight in weights.items() if cells[group, pid][0]
        ))))
        for group in dict.fromkeys(categories.values())
    }


def resolve_content(results: dict, content: dict | None) -> dict:
    """Schema 2 is the current template; schema 1 remains replay-compatible."""
    c = copy.deepcopy(content or {})
    schema = c.get("schema", 1)
    if schema not in (1, 2):
        raise ValueError(f"未知阅读版内容schema：{schema}")
    if schema == 1:
        return c

    natural = [q for q in results.get("questions") or []
               if (q.get("tier") or "L2") in NATURAL_TIERS]
    named = [q for q in results.get("questions") or [] if q not in natural]
    findings = c.setdefault("findings", {})
    if findings.get("layout", "columns") not in ("columns", "stacked"):
        raise ValueError("findings.layout 须为 columns 或 stacked")
    conclusions = findings.get("conclusions") or []
    scopes = {item.get("scope") for item in conclusions}
    required = ({"natural"} if natural else set()) | ({"brand"} if named else set())
    if scopes != required:
        raise ValueError(f"schema 2 结论须对应本批自然/品牌范围：{sorted(required)}")
    for item in conclusions:
        if not item.get("title") or not item.get("text"):
            raise ValueError("每条结论需要title和text；只描述本批回答")
        metrics = item.get("metrics", [])
        if not isinstance(metrics, list) or any(
            not isinstance(metric, dict)
            or any(not isinstance(metric.get(key), str) or not metric[key].strip() for key in ("label", "value"))
            for metric in metrics
        ):
            raise ValueError("结论指标须为列表，每项用label和value填写非空文字")
    evidence = findings.get("evidence") or []
    if not evidence or any(not all(item.get(key) for key in ("response_id", "quote", "analysis")) for item in evidence):
        raise ValueError("schema 2 需要典型原答证据：response_id、quote与analysis；quote须逐字匹配")
    for field in ("summary", "takeaway"):
        if any(field in item and (not isinstance(item[field], str) or not item[field].strip()) for item in evidence):
            raise ValueError(f"典型原答的 {field} 须为非空文字")
    if findings.get("cases"):
        raise ValueError("schema 2 使用结论→典型证据→完整问答；请将旧cases内容整理到conclusions/evidence")
    findings["cases"] = []
    review = c.setdefault("answer_review", {"source": "results"})
    if not isinstance(review, dict) or not (review.get("path") or review.get("source") == "results"):
        raise ValueError("schema 2 必须提供answer_review.path或source=results的完整问答")
    if review.get("path") and review.get("source"):
        raise ValueError("answer_review.path与source不能同时指定")
    review.setdefault("layout", "stacked")
    if review.get("source") == "results":
        from .report_reader_evidence import _classification
        _classification({q["id"] for q in named}, review.get("brand_evaluation_ids"),
                        review.get("brand_cognition_ids"))

    categories = c.setdefault("categories", {})
    show_targets = categories.setdefault("show_targets", False)
    policy = categories.setdefault("target_policy", "productized-v1")
    rates = category_rates(results)
    if policy == "productized-v1":
        targets = {group: standard_target(rate) for group, rate in rates.items()}
        if "targets" in categories and categories["targets"] != targets:
            raise ValueError("targets与服务标准冲突；自定义目标请设target_policy=custom并填写target_source")
        categories["targets"] = targets
        if show_targets:
            categories["note"] = (categories.get("note", "") + " " + STANDARD_NOTE).strip()
    elif policy == "custom":
        if set(categories.get("targets") or {}) != set(rates) or not categories.get("target_source"):
            raise ValueError("自定义目标需要覆盖全部自然词组，并用target_source写明依据")
        for target in categories["targets"].values():
            if target != "维持90%以上":
                standard_target(target)  # finite number and range only; does not map the custom goal
    else:
        raise ValueError(f"未知目标政策：{policy}")

    appendix = c.setdefault("appendix", {})
    appendix.setdefault("label", "补充资料")
    appendix.setdefault("sections", ["sources", "method"])
    c.setdefault("appendix_headline", "信源与检测方法。")
    c.setdefault("extra_facts", [])
    labels = c.setdefault("labels", {})
    for key, value in {"category": "词组", "scenario": "需求场景", "questionNoun": "咨询题", "answerNoun": "自然回答"}.items():
        labels.setdefault(key, value)
    method = c.setdefault("method", {})
    method.setdefault("extra", []).append(
        "**品牌观察**　点名题不进入自然提及率、首推率、综合排名和综合分；"
        "评价题仅统计有效推荐值，未评分不强行记0，认知题不混入评价均值。"
    )
    if policy == "productized-v1":
        method["extra"].append("**目标提及率**　" + STANDARD_NOTE)
    else:
        method["extra"].append("**目标提及率**　按本项目确认的自定义目标，依据：" + str(categories["target_source"]))
    return c
