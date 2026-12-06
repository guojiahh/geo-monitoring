"""Optional, offline question × platform reader for the branded report template.

The supplied reading data may add reviewed recommendation values, but may not
replace a source question, answer, mention decision, or citation.
"""
from __future__ import annotations

import json
import copy
import math
from html import escape
from pathlib import Path

HERE = Path(__file__).resolve().parent
NATURAL_TIERS = {"L1", "L2", "L3"}


def _index(items: list, key: str, label: str) -> dict:
    """Reject ambiguous IDs before building maps used by the browser."""
    if not isinstance(items, list) or not items:
        raise ValueError(f"{label}必须为非空列表")
    ids = [item.get(key) if isinstance(item, dict) else None for item in items]
    if any(not isinstance(value, str) or not value.strip() for value in ids):
        raise ValueError(f"{label}含空或无效标识")
    if len(set(ids)) != len(ids):
        raise ValueError(f"{label}含重复标识")
    return dict(zip(ids, items))


def _classification(named: set, evaluation, cognition) -> tuple[list, list]:
    if named and (evaluation is None or cognition is None):
        raise ValueError("有品牌点名题时须显式列出评价题与认知题，不按题号猜测")
    evaluation = [] if evaluation is None else evaluation
    cognition = [] if cognition is None else cognition
    for values in (evaluation, cognition):
        if not isinstance(values, list) or any(not isinstance(v, str) for v in values):
            raise ValueError("品牌评价题与认知题必须为题目ID列表")
        if len(values) != len(set(values)):
            raise ValueError("品牌评价题或认知题含重复ID")
    if set(evaluation) & set(cognition) or set(evaluation) | set(cognition) != named:
        raise ValueError("品牌评价题与认知题必须分开并完整覆盖品牌题")
    return list(evaluation), list(cognition)


def build_review_data(results: dict, evaluation_ids=None, cognition_ids=None) -> dict:
    """Build a presentation-only reading payload from this batch's results.

    Brand question classifications are supplied by the caller, never inferred
    from a project-specific ID convention. Reviewed external scores remain an
    explicit ``answer_review.path`` workflow; this function uses only results.
    """
    meta = results.get("meta") or {}
    focus = meta.get("brand")
    source_q = _index(results.get("questions") or [], "id", "原始题单")
    source_a = _index(results.get("responses") or [], "id", "原始回答")
    named = {qid for qid, q in source_q.items() if q.get("tier") not in NATURAL_TIERS}
    evaluation, cognition = _classification(named, evaluation_ids, cognition_ids)
    scores = {}
    for score in results.get("scores") or []:
        if score.get("subject") != focus:
            continue
        rid = score.get("response_id")
        if rid not in source_a or rid in scores:
            raise ValueError("主体评分含未知或重复回答ID")
        scores[rid] = score
    answers = []
    for rid, original in source_a.items():
        score = scores.get(rid) or {}
        quote = score.get("evidence_quote") or ""
        text = original.get("answer_text") or ""
        answers.append({
            "id": rid, "question_id": original.get("question_id"),
            "platform_tag": original.get("platform_tag"), "answer_text": text,
            "citations": copy.deepcopy(original.get("citations") or []),
            "mentioned": bool(original.get("mentioned")),
            "brand_order": list(original.get("brand_order") or []),
            "recommend_value": score.get("recommend_value"),
            "evidence_quote": quote if isinstance(quote, str) and quote in text else "",
        })
    review = {
        "schema": 1, "brand": focus, "aliases": list(meta.get("aliases") or [focus]),
        "platforms": [{"id": p["tag"], "name": p.get("label") or p["tag"], "weight": p.get("weight", 0)}
                      for p in meta.get("platforms") or []],
        "questions": [{k: q.get(k, "") for k in ("id", "text", "track", "tier")} for q in source_q.values()],
        "answers": answers, "brand_evaluation_ids": evaluation, "brand_cognition_ids": cognition,
    }
    _payload(results, review, focus)
    return review


def _payload(results: dict, review_data: dict, focus: str) -> dict:
    if not isinstance(focus, str) or not focus.strip() or focus != (results.get("meta") or {}).get("brand"):
        raise ValueError("问答阅读主体与原始结果不一致")
    if review_data.get("schema") != 1 or review_data.get("brand") != focus:
        raise ValueError("问答阅读数据版本或主体与本批结果不一致")
    source_q = _index(results.get("questions") or [], "id", "原始题单")
    source_a = _index(results.get("responses") or [], "id", "原始回答")
    questions = review_data.get("questions") or []
    answers = review_data.get("answers") or []
    if set(_index(questions, "id", "问答阅读题单")) != set(source_q):
        raise ValueError("问答阅读数据的题单不完整或含重复题")
    if set(_index(answers, "id", "问答阅读回答")) != set(source_a):
        raise ValueError("问答阅读数据的回答不完整或含重复回答")
    source_platforms = list(_index((results.get("meta") or {}).get("platforms") or [], "tag", "登记平台").values())
    platforms = [{"id": p["tag"], "name": p.get("label") or p["tag"],
                  "weight": float(p.get("weight") or 0)}
                 for p in source_platforms]
    if any(not math.isfinite(p["weight"]) or p["weight"] < 0 for p in platforms) or sum(p["weight"] for p in platforms) <= 0:
        raise ValueError("平台权重须为非负有限数且合计大于0")
    pids = {p["id"] for p in platforms}
    qs = []
    for q in questions:
        original = source_q[q["id"]]
        if not isinstance(q.get("text"), str) or not q["text"].strip() or q.get("tier") not in NATURAL_TIERS | {"L4"}:
            raise ValueError(f"题面或题层无效：{q['id']}")
        for key in ("text", "track", "tier"):
            if q.get(key, "") != original.get(key, ""):
                raise ValueError(f"问答阅读题面或分组发生变化：{q['id']} / {key}")
        qs.append({k: q.get(k, "") for k in ("id", "text", "track", "tier")})
    cells = set()
    cleaned = []
    for a in answers:
        original = source_a[a["id"]]
        if a.get("question_id") not in source_q:
            raise ValueError(f"回答关联未知题目：{a['id']}")
        if not isinstance(a.get("answer_text"), str) or not a["answer_text"].strip():
            raise ValueError(f"完整回答为空或无效：{a['id']}")
        for key in ("question_id", "platform_tag", "answer_text", "citations"):
            if a.get(key, [] if key == "citations" else "") != original.get(key, [] if key == "citations" else ""):
                raise ValueError(f"问答阅读原始回答发生变化：{a['id']} / {key}")
        if a.get("platform_tag") not in pids:
            raise ValueError(f"问答阅读含未登记平台：{a['id']}")
        if bool(a.get("mentioned")) != bool(original.get("mentioned")):
            raise ValueError(f"问答阅读提及判定变化：{a['id']}")
        if (a.get("brand_order") or []) != (original.get("brand_order") or []):
            raise ValueError(f"问答阅读品牌顺序变化：{a['id']}")
        pair = (a["question_id"], a["platform_tag"])
        if pair in cells:
            raise ValueError("本问答阅读模块要求每题每平台一份回答")
        cells.add(pair)
        value = a.get("recommend_value")
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1):
            raise ValueError(f"推荐值超出0—1范围：{a['id']}")
        quote = a.get("evidence_quote") or ""
        if quote and quote not in a["answer_text"]:
            raise ValueError(f"评分引文不在原始回答中：{a['id']}")
        cleaned.append({k: a.get(k) for k in (
            "id", "question_id", "platform_tag", "answer_text", "citations",
            "mentioned", "brand_order", "recommend_value", "evidence_quote")})
    if cells != {(q["id"], p["id"]) for q in qs for p in platforms}:
        raise ValueError("问答阅读缺少题目×平台单元")
    named = {q["id"] for q in qs if q["tier"] not in NATURAL_TIERS}
    evaluation, cognition = _classification(named, review_data.get("brand_evaluation_ids"), review_data.get("brand_cognition_ids"))
    aliases = review_data.get("aliases") or [focus]
    if not isinstance(aliases, list) or any(not isinstance(alias, str) for alias in aliases):
        raise ValueError("品牌别名须为字符串列表")
    return {"brand": focus, "platforms": platforms, "questions": qs, "answers": cleaned,
            "aliases": sorted(set([focus] + aliases), key=len, reverse=True),
            "evaluationIds": evaluation, "cognitionIds": cognition}


def _summaries(items, question_ids, responses, label):
    if not isinstance(items, dict) or set(items) != set(question_ids):
        raise ValueError(f"{label}题摘要须逐一覆盖{label}题")
    answers = {a["id"]: a for a in responses}
    summaries = {}
    for qid, item in items.items():
        if not isinstance(item, dict) or any(
            not isinstance(item.get(key), str) or not item[key].strip() for key in ("title", "text", "response_id")
        ):
            raise ValueError(f"{label}题摘要须含标题、结论和同题回答ID：{qid}")
        answer = answers.get(item["response_id"])
        if not answer or answer["question_id"] != qid:
            raise ValueError(f"{label}题摘要引用的回答须来自本题：{qid}")
        summaries[qid] = {"title": item["title"], "text": item["text"], "platformId": answer["platform_tag"]}
    return summaries


def render_answer_review(
    results: dict, review_data: dict, focus: str, *, headline: str | None = None, layout: str = "tabs",
    cognition_summaries: dict | None = None, brand_summaries: dict | None = None,
) -> str:
    """Return a self-contained fragment; does not mutate results or caller data."""
    if layout not in ("tabs", "stacked"):
        raise ValueError("answer_review.layout 须为 tabs 或 stacked")
    clean = _payload(results, review_data, focus)
    if cognition_summaries is not None and brand_summaries is not None:
        raise ValueError("answer_review.brand_summaries 与 cognition_summaries 须二选一")
    if brand_summaries is not None:
        ids = clean["evaluationIds"] + clean["cognitionIds"]
        summaries = _summaries(brand_summaries, ids, clean["answers"], "品牌点名")
        if summaries:
            clean["brandSummaries"] = summaries
    elif cognition_summaries is not None:
        summaries = _summaries(cognition_summaries, clean["cognitionIds"], clean["answers"], "认知")
        if summaries:
            clean["cognitionSummaries"] = summaries
    natural_count = sum(q["tier"] in NATURAL_TIERS for q in clean["questions"])
    named_count = len(clean["questions"]) - natural_count
    payload = json.dumps(clean, ensure_ascii=False,
                         separators=(",", ":")).replace("<", "\\u003c")
    css = (HERE / "report_reader_evidence.css").read_text(encoding="utf-8")
    js = (HERE / "report_reader_evidence.js").read_text(encoding="utf-8")
    title = escape(headline or "逐题查看各平台的原始回答")
    natural_table = '<div class="ar-scroll"><table id="ar-matrix" class="ar-matrix"></table></div>'
    brand_table = '<div class="ar-scroll"><table id="ar-brand-matrix" class="ar-matrix"></table></div>'
    scroll_hint = f'<p class="ar-scroll-hint">窄屏可在表格内左右滑动，查看全部 {len(clean["platforms"])} 个平台。</p>'
    if clean.get("brandSummaries"):
        natural_table += scroll_hint
        brand_table = '''<table id="ar-brand-summary-table" class="ar-brand-summary-table" role="table">
<caption class="ar-sr">品牌点名题的原题、结论及各平台回答</caption>
<thead role="rowgroup"><tr role="row"><th scope="col" role="columnheader">问题</th>
<th scope="col" role="columnheader">结论</th><th scope="col" role="columnheader">原答</th></tr></thead>
<tbody id="ar-brand-summary-rows" role="rowgroup"></tbody></table>'''
        scroll_hint = ""
    elif clean.get("cognitionSummaries"):
        natural_table += scroll_hint
        brand_table = f'''<div id="ar-brand-evaluations">{brand_table}{scroll_hint}</div>
<section id="ar-cognition" aria-labelledby="ar-cognition-heading">
<h4 id="ar-cognition-heading">品牌与产品认知</h4><ol id="ar-cognition-list" class="ar-cognition-list"></ol></section>
<p id="ar-brand-empty" class="ar-empty" hidden>当前没有符合条件的点名题。</p>'''
        scroll_hint = ""
    if layout == "stacked":
        layout_attr = ' data-ar-layout="stacked"'
        tabs = ""
        mode_note = ""
        panels = "\n".join(
            f'<section class="ar-scope" id="ar-{scope}-panel" aria-labelledby="ar-{scope}-heading">'
            f'<h3 id="ar-{scope}-heading">{label} <small>{count:,} 题</small></h3>'
            f'<p id="ar-{scope}-note" class="ar-note"></p>{table}</section>'
            for scope, label, count, table in (
                ("natural", "产品与需求 · 自然题", natural_count, natural_table),
                ("brand", "品牌印象 · 点名题", named_count, brand_table),
            )
            if count
        )
    else:
        layout_attr = ""
        initial_natural = bool(natural_count)
        tabs = f'''<div class="ar-tabs" role="tablist" aria-label="选择问题口径">
<button type="button" class="ar-tab" id="ar-tab-natural" data-mode="natural" role="tab" aria-selected="{str(initial_natural).lower()}" aria-controls="ar-natural-panel" tabindex="{0 if initial_natural else -1}"{" hidden" if not natural_count else ""}>产品与需求 · 自然题 <span>{natural_count}题</span></button>
<button type="button" class="ar-tab" id="ar-tab-brand" data-mode="brand" role="tab" aria-selected="{str(not initial_natural).lower()}" aria-controls="ar-brand-panel" tabindex="{-1 if initial_natural else 0}"{" hidden" if not named_count else ""}>品牌印象 · 点名题 <span>{named_count}题</span></button></div>'''
        mode_note = '<p id="ar-mode-note" class="ar-note"></p>'
        panels = f'''<div id="ar-natural-panel" role="tabpanel" aria-labelledby="ar-tab-natural"{" hidden" if not initial_natural else ""}>{natural_table}</div>
<div id="ar-brand-panel" role="tabpanel" aria-labelledby="ar-tab-brand"{" hidden" if initial_natural else ""}>{brand_table}</div>'''
    return f'''<section id="answer-review" class="ar" aria-labelledby="ar-heading"{layout_attr}><div class="section-inner block">
<style>{css}</style>
<div class="ar-heading"><p class="overline">完整问答</p><h2 id="ar-heading">{title}</h2><p class="ar-intro">共 {len(clean['questions']):,} 道题、{len(clean['answers']):,} 份回答。选择题目对应的平台阅读原答。</p></div>
<div class="ar-controls">{tabs}
<label class="ar-search-label"><span>搜索问题或回答</span><input id="ar-search" type="search" placeholder="输入产品、品牌或回答关键词" autocomplete="off"></label></div>
{mode_note}<p id="ar-search-count" class="ar-note" role="status"></p>
{panels}
{scroll_hint}
<dialog id="ar-dialog" class="ar-dialog" aria-labelledby="ar-dialog-question"><div class="ar-dialog-head"><div><p id="ar-dialog-meta" class="ar-note"></p><h3 id="ar-dialog-question"></h3></div><button id="ar-close" type="button" aria-label="关闭完整回答">关闭 ×</button></div>
<div id="ar-answer-platforms" class="ar-answer-platforms" role="group" aria-label="切换同题平台"></div>
<div class="ar-answer-content"><p id="ar-answer-status" class="ar-answer-status"></p><div id="ar-score-evidence" class="ar-score-evidence" hidden></div><article id="ar-answer-body" class="ar-answer-body" aria-label="平台完整回答"></article><div id="ar-answer-sources" class="ar-answer-sources"></div></div></dialog>
<script id="answer-review-data" type="application/json">{payload}</script><script>{js}</script></div></section>'''
