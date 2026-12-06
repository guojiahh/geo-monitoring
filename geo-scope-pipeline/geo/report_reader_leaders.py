"""Aggregate and render per-question comparisons grounded in a batch's original answers."""
from collections import Counter
from fractions import Fraction
from html import escape

from .report_reader_contract import NATURAL_TIERS


def _candidate_positions(candidates, text, rid):
    if not isinstance(candidates, list):
        raise ValueError(f"每份回答需要品牌或产品候选列表：{rid}")
    positions = {}
    for item in candidates:
        if not isinstance(item, dict):
            raise ValueError(f"候选对象需要规范名称和原文：{rid}")
        name, alias = item.get("name"), item.get("alias")
        if not all(isinstance(value, str) and value.strip() for value in (name, alias)):
            raise ValueError(f"候选对象缺少名称或原文：{rid}")
        # Reviewers can identify a later use when an earlier occurrence was only a citation.
        start = item.get("start", text.find(alias))
        if type(start) is not int or start < 0 or not text.startswith(alias, start):
            raise ValueError(f"候选名称无法在回答指定位置核对：{rid} / {name}")
        positions[name] = min(positions.get(name, start), start)
    return positions


def summarize_question_signals(cells, answers_by_id):
    """Compare per-answer coverage, explicit recommendations and first appearances, in order."""
    totals = {}
    seen_platforms = set()
    question_ids = set()
    for cell in cells:
        rid = cell.get("response_id")
        answer = answers_by_id.get(rid)
        platform = cell.get("platform_tag")
        if not answer or platform != answer["platform_tag"] or platform in seen_platforms:
            raise ValueError(f"逐题比较需使用同题各平台的一份原答：{rid}")
        seen_platforms.add(platform)
        question_ids.add(answer["question_id"])
        if len(question_ids) > 1:
            raise ValueError("逐题比较只可汇总同一道题的回答")
        text = answer["answer_text"]
        positions = _candidate_positions(cell.get("candidates"), text, rid)
        explicit = cell.get("explicit", [])
        if not isinstance(explicit, list) or not all(isinstance(b, str) and b in positions for b in explicit):
            raise ValueError(f"明确推荐的对象须属于这份回答的候选：{rid}")
        quotes = cell.get("explicit_quotes", [])
        if (not isinstance(quotes, list) or (explicit and not quotes)
                or not all(isinstance(q, str) and q.strip() and q in text for q in quotes)):
            raise ValueError(f"明确推荐须提供对应回答的逐字引文：{rid}")
        first = min(positions.values(), default=None)
        for name, start in positions.items():
            row = totals.setdefault(name, {"name": name, "mentions": 0, "explicit": 0, "first": 0})
            row["mentions"] += 1
            row["explicit"] += int(name in explicit)
            row["first"] += int(start == first)
    criteria = ("mentions", "explicit", "first")
    # A stable name order makes ties deterministic without letting the name break a tie.
    counts = sorted(totals.values(), key=lambda r: (-r["mentions"], -r["explicit"], -r["first"], r["name"]))
    front = counts
    decision = "none"
    for criterion in criteria:
        if not front:
            break
        front = [r for r in front if r[criterion] == front[0][criterion]]
        if len(front) == 1:
            decision = criterion
            break
    if len(front) > 1:
        decision = "tie"
    return {"winners": [r["name"] for r in front], "counts": counts,
            "answer_count": len(seen_platforms), "decision": decision}


def _strict_result(row, answers):
    votes = Counter()
    voting = 0
    for cell in row["cells"]:
        rid = cell["response_id"]
        quotes = cell.get("quotes") or [cell.get("quote")]
        if not isinstance(quotes, list) or not all(
                isinstance(t, str) and t.strip() and t in answers[rid]["answer_text"] for t in quotes):
            raise ValueError(f"逐题推荐缺少对应回答的逐字证据：{rid}")
        brands = cell.get("brands")
        if (not isinstance(brands, list) or not all(isinstance(b, str) and b.strip() for b in brands)
                or len(set(brands)) != len(brands)):
            raise ValueError(f"逐题推荐的首选品牌应为无重复的名称列表：{rid}")
        if brands:
            voting += 1
            for brand in brands:
                votes[brand] += Fraction(1, len(brands))
    highest = max(votes.values(), default=0)
    winners = [b for b in votes if votes[b] == highest]
    reported = row.get("winners")
    if (not isinstance(reported, list) or len(reported) != len(winners)
            or set(reported) != set(winners) or row.get("voting_platforms") != voting):
        raise ValueError(f"逐题首选及表态数与平台复核票不符：{row['id']}")
    return {"winners": winners, "voting_platforms": voting}


def _question_summaries(results, review, frequency):
    platforms = {p["tag"] for p in results["meta"]["platforms"]}
    questions = [q for q in results["questions"] if (q.get("tier") or "L2") in NATURAL_TIERS]
    answers = {r["id"]: r for r in results["responses"]}
    items = review.get("questions", [])
    rows = {q["id"]: q for q in items}
    if len(rows) != len(items) or set(rows) != {q["id"] for q in questions}:
        raise ValueError("逐题推荐必须逐一覆盖本批全部自然题")
    summaries = []
    for q in questions:
        row = rows[q["id"]]
        track = q.get("track") or q.get("persona") or "未分组"
        if row.get("text") != q["text"] or row.get("track") != track:
            raise ValueError(f"逐题推荐题面或词组与本批不符：{q['id']}")
        cells = row.get("cells", [])
        if len(cells) != len(platforms) or {c["platform_tag"] for c in cells} != platforms:
            raise ValueError(f"逐题推荐需覆盖每个实测平台各一次：{q['id']}")
        for cell in cells:
            rid = cell.get("response_id")
            response = answers.get(rid)
            if not response or (response["question_id"], response["platform_tag"]) != (q["id"], cell["platform_tag"]):
                raise ValueError(f"逐题推荐与本批回答不符：{rid}")
        if frequency:
            result = summarize_question_signals(cells, answers)
            for key, value in result.items():
                if key in row and row[key] != value:
                    raise ValueError(f"逐题汇总与原答信号不符：{q['id']} / {key}")
        else:
            result = _strict_result(row, answers)
        summaries.append((q["text"], result))
    return summaries


def signal_result_note(summary):
    """Plain-language support for the winners, all of whom share the same winning metrics."""
    if not summary["winners"]:
        return ""
    row = summary["counts"][0]
    label = f'{summary["answer_count"]} 个平台中，{row["mentions"]} 个平台的回答提到'
    if summary["decision"] == "explicit":
        label += f' · {row["explicit"]} 个平台明确推荐'
    elif summary["decision"] == "first":
        label += f' · {row["first"]} 个平台最先提到'
    elif summary["decision"] == "tie":
        label = (f'并列 · 各有 {row["mentions"]} 个平台的回答提到、'
                 f'{row["explicit"]} 个平台明确推荐、{row["first"]} 个平台最先提到')
    return label


def render_question_leaders(results, review, category):
    mode = review.get("mode", "explicit-vote")
    if mode not in {"explicit-vote", "mention-frequency"}:
        raise ValueError(f"未知逐题汇总方式：{mode}")
    frequency = mode == "mention-frequency"
    summaries = _question_summaries(results, review, frequency)
    if not summaries:
        return ""
    cells = []
    outcomes = Counter()
    for question, summary in summaries:
        names = summary["winners"]
        winners = "、<wbr>".join(escape(b) for b in names) if frequency else "、".join(escape(b) for b in names)
        if frequency:
            outcomes[min(len(names), 2)] += 1
            result = (f'<strong class="ql-name">{winners}</strong>' if names
                      else '<span class="ql-empty">未列出具体候选对象</span>')
            note = signal_result_note(summary)
            if note:
                result += f"<small>{escape(note)}</small>"
        else:
            result = winners or "未形成明确首选"
            if len(summary["winners"]) > 1:
                result += "（并列）"
            if summary["voting_platforms"] == 1:
                result += "<small>仅一个平台明确表态</small>"
        cells.append(f'<tr><th scope="row">{escape(question)}</th><td>{result}</td></tr>')
    disclosure = ""
    if frequency:
        description = (f'共 {sum(outcomes.values())} 道自然题，{outcomes[1]} 道有一个领先对象，'
                       f'{outcomes[2]} 道并列，{outcomes[0]} 道未列出具体候选对象。')
        disclosure = ('<details class="reader-method"><summary>怎样判断每道题谁领先？</summary>'
                      '<p>同一道题，各平台按相同权重比较。先看有多少个平台提到这个候选，同一平台多次点名只计一次。'
                      '提到的平台数相同，先比较哪个候选获更多平台明确推荐，再比较哪个候选被更多平台最先提到。'
                      '三项仍相同则并列。候选可包括榜外品牌、产品、服务及机构。</p></details>')
    else:
        description = '每个平台按原回答中的明确首选投一票，共同首选均分一票。列出得票最多的品牌或具名产品，以及未形成首选的原题。'
    title = "逐题对照 · AI 最推荐谁？" if frequency else "逐题表现 · AI 最推荐哪个品牌？"
    winner_heading = "AI 最推荐谁" if frequency else "AI 最推荐的品牌"
    return (f'<section class="ct-panel ql-panel" id="question-leaders" aria-labelledby="ql-title">'
            f'<h3 id="ql-title">{title}</h3><p class="ct-note" id="ql-note">{description}</p>'
            '<table id="ql-table" aria-labelledby="ql-title" aria-describedby="ql-note">'
            f'<thead><tr><th scope="col">检测原题</th><th scope="col">{winner_heading}</th></tr></thead>'
            f'<tbody>{"".join(cells)}</tbody></table>{disclosure}</section>')
