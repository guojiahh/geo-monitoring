#!/usr/bin/env python3
"""AI 可见度阅读版渲染器：results.json + 品牌页面内容 → 单文件交互网页。

由一份已上线的品牌专属报告网页沉淀而来。原网页的数据、文案与样式写死在一次性脚本里，
换品牌只能整套复制改写；本文件把它拆成两层：

- **数据层**：全部从流水线 results.json 计算——自然口径（L1–L3）回答、按平台权重汇总的
  提及率与首推率、品类与决策场景拆解、逐题结果、品牌 × 平台计数矩阵、网页引用域名；
  综合分走流水线写死的口径（report_board._score，40/30/30），与 geo-board 仪表盘同源。
- **内容层**：2.x使用schema 2。默认纵向展示两类完整问答，词组表展示本批实测指标。
  服务目标用于同题复测。品牌官方标志与配色必需。历史schema 1继续兼容旧内容结构。

硬约束：任何数字都可回溯 results.json；内容层只能补充文案、目标和人工核查结论，
不能改写实测数字。唯一例外是 content.ranking——沿用外部报告的综合分时必须写明出处，
页面方法说明会同步披露。
"""
from __future__ import annotations

import base64
import colorsys
import json
import mimetypes
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from urllib.parse import urlparse

from .blend import natural as blend_natural
from .report_board import W_MIND, W_RANK, W_WOM, _score
from .report_reader_contract import NATURAL_TIERS

HERE = Path(__file__).resolve().parent
CSS = HERE / "report_reader.css"
JS = HERE / "report_reader.js"
BJ = timezone(timedelta(hours=8))
ALL_SCOPE = "全部"
TOKENS = ("ink", "ink_soft", "text_2", "muted", "navy", "hero_bg", "footer", "cell", "accent", "accent_ink",
          "accent_soft", "accent_head", "accent_on_dark", "accent_glow", "wash", "appendix", "surface_1", "surface_2",
          "paper_warm", "line", "line_strong", "bar", "shade_1", "shade_2", "shade_3", "shade_4", "shade_5",
          "shade_4_text", "shade_5_text", "on_dark", "on_dark_line", "hero_shade_a", "hero_shade_b")
HEXCOL = re.compile(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?")
FONT_STACK = re.compile(r"[\w\s,\"'\-\u4e00-\u9fff]+")
DEFAULT_LABELS = {"category": "品类", "scenario": "决策场景", "questionNoun": "选购题",
                  "answerNoun": "选购回答"}


# ── 小工具 ────────────────────────────────────────────────────────────────

def _pack(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")


def _fill(text: str, facts: dict) -> str:
    """内容里的 {{键}} 换成本批实测数（brand、mention、zero 等，见 facts）。未知键原样保留。"""
    return re.sub(r"\{\{(\w+)\}\}", lambda m: str(facts.get(m.group(1), m.group(0))), str(text))


def _rich(text, facts) -> str:
    """转义后只放行三种标记：**加粗**、换行、[文字](#锚点 或 https 地址)。"""
    out = escape(_fill(text, facts))
    out = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", out)
    out = re.sub(r"\[([^\]]+)\]\(((?:#|https://)[^)\s]+)\)", r'<a href="\2">\1</a>', out)
    return out.replace("\n", "<br>")


def _cn(n: int) -> str:
    """十以内写汉字（五个平台、五类场景），与中文报告行文一致；更大的数保留阿拉伯数字。"""
    return "零一二三四五六七八九十"[n] if 0 <= n <= 10 else str(n)


def _pct1(value) -> str:
    return f"{value:.1f}%"


def _target_text(value) -> str:
    return str(value) + "%" if isinstance(value, (int, float)) else str(value)


def _domain(url: str) -> str | None:
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return None
    parts = host.split(".")
    if len(parts) >= 3 and ".".join(parts[-2:]) in {"com.cn", "net.cn", "org.cn", "gov.cn", "edu.cn", "com.hk", "com.tw"}:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _window(meta: dict) -> tuple[str, str]:
    """(检测日期 YYYY-MM-DD, 'YYYY-MM-DD HH:MM–HH:MM（北京时间）')。"""
    try:
        start = datetime.fromisoformat(meta["collected_start"]).astimezone(BJ)
        end = datetime.fromisoformat(meta["collected_end"]).astimezone(BJ)
    except (KeyError, TypeError, ValueError):
        return "", ""
    if end.second or end.microsecond:  # 结束时刻向上取整到分钟，窗口才包含最后一条回答
        end = end.replace(second=0, microsecond=0) + timedelta(minutes=1)
    tail = end.strftime("%H:%M") if end.date() == start.date() else end.strftime("%Y-%m-%d %H:%M")
    return start.strftime("%Y-%m-%d"), f"{start:%Y-%m-%d %H:%M}–{tail}（北京时间）"


# ── 品牌配色 ──────────────────────────────────────────────────────────────
# 每份报告的颜色都取自该品牌官网（标志色、官网样式中的品牌色），不使用固定配色。
# 内容层只需给 primary（品牌主色）和可选 accent（品牌强调色）；其余浅底、线条、矩阵色阶、
# 深色区文字由这里推导，并逐对校验 WCAG 对比度。显式写出的变量优先于推导值。

def _rgb(h: str) -> tuple[int, int, int]:
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def _hex(c) -> str:
    return "#{:02x}{:02x}{:02x}".format(*(max(0, min(255, round(x))) for x in c))


def _mix(a: str, b: str, t: float) -> str:
    """a 与 b 按 t 混合：t=0 为 a，t=1 为 b。"""
    return _hex(x + (y - x) * t for x, y in zip(_rgb(a), _rgb(b)))


def _tint(color: str, lightness: float, sat_cap: float) -> str:
    """保留品牌色相，按指定明度生成浅色或色阶；饱和度封顶，避免浅底过艳。近黑品牌色也能得到带色调的浅色。"""
    h, _, sat = colorsys.rgb_to_hls(*(x / 255 for x in _rgb(color)))
    return _hex(255 * x for x in colorsys.hls_to_rgb(h, lightness, min(sat, sat_cap)))


def _lum(h: str) -> float:
    def ch(c):
        c /= 255
        return c / 12.92 if c <= .03928 else ((c + .055) / 1.055) ** 2.4
    r, g, b = (ch(c) for c in _rgb(h))
    return .2126 * r + .7152 * g + .0722 * b


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_lum(a[:7]), _lum(b[:7])), reverse=True)
    return (la + .05) / (lb + .05)


def _until(color: str, toward: str, against: list[str], ratio: float) -> str:
    """把 color 逐步向 toward（黑或白）调整，直到对 against 中每个底色都达到 ratio。"""
    for i in range(0, 101):
        c = _mix(color, toward, i / 100)
        if all(contrast(c, bg) >= ratio for bg in against):
            return c
    return toward


def derive_theme(primary: str, accent: str | None = None, dark: str | None = None) -> dict:
    """primary 品牌主色；accent 品牌强调色（缺省同主色）；dark 官网的深色（导航底、标志文字等）。
    主色偏亮（对白底不足 3:1，如亮黄、浅蓝）又没给 dark 时，深色区用带主色调的近黑色，避免把亮色压成浑浊的暗色。"""
    P = primary.lower()
    A = (accent or primary).lower()
    W, K = "#ffffff", "#000000"
    base = (dark or (P if contrast(P, W) >= 3 else _mix(P, K, .85))).lower()
    ink = _until(base, K, [W], 10)
    navy = _until(base, K, [W], 8)
    wash = _tint(P, .945, .3)
    appendix = _tint(P, .962, .14)
    t = {
        "ink": ink, "ink_soft": _until(_mix(ink, W, .12), K, [W, wash], 7),
        "text_2": _until(_mix(ink, W, .25), K, [W, wash], 6.5),
        "muted": _until(_mix(ink, W, .42), K, [W, wash, appendix], 4.6),
        "navy": navy, "hero_bg": navy, "footer": _mix(navy, K, .2), "cell": navy,
        "accent": A,
        "accent_ink": _until(A, K, [W, wash, _mix(A, W, .94)], 4.6),
        "accent_soft": _tint(A, .97, .5), "accent_head": _tint(A, .9, .45),
        "accent_on_dark": _until(A, W, [navy], 4.8), "accent_glow": A + "61",
        "wash": wash, "appendix": appendix, "surface_1": _tint(P, .955, .3), "surface_2": _tint(P, .92, .3),
        "paper_warm": _tint(A, .965, .4),
        "line": _tint(ink, .87, .18), "line_strong": _tint(ink, .7, .18), "bar": _tint(navy, .32, .4),
        "on_dark": _until(_mix(navy, W, .86), W, [navy], 9), "on_dark_line": _mix(navy, W, .5),
        "hero_shade_a": navy + "a3", "hero_shade_b": navy + "5e",
    }
    for i, light in enumerate((.925, .86, .76, .58, .4), 1):
        t[f"shade_{i}"] = _tint(P, light, .38)  # 色阶沿用品牌主色的色相
    for i in (4, 5):
        bg = t[f"shade_{i}"]
        text = W if contrast(W, bg) >= contrast(ink, bg) else ink
        if contrast(text, bg) < 4.6:  # 中间色调两种文字都不够清楚：把色块推向能读的一侧
            bg = _until(bg, W, [ink], 4.6) if text == ink else _until(bg, navy, [W], 4.6)
        t[f"shade_{i}"], t[f"shade_{i}_text"] = bg, text
    return t


CONTRAST_PAIRS = [  # (前景, 背景, 最低对比度, 用途)
    ("ink", "#ffffff", 7, "正文"), ("text_2", "#ffffff", 4.5, "次要文字"), ("muted", "#ffffff", 4.5, "注释"),
    ("muted", "wash", 4.5, "品类区注释"), ("muted", "appendix", 4.5, "附录注释"),
    ("accent_ink", "#ffffff", 4.5, "小标题"), ("accent_ink", "accent_soft", 4.5, "目标列"),
    ("#ffffff", "navy", 7, "服务区标题"), ("on_dark", "navy", 4.5, "服务区正文"),
    ("accent_on_dark", "navy", 4.5, "服务区强调"), ("#ffffff", "cell", 4.5, "矩阵深色格"),
    ("shade_4_text", "shade_4", 4.5, "矩阵第 4 档"), ("shade_5_text", "shade_5", 4.5, "矩阵第 5 档"),
]


def resolve_theme(theme: dict | None) -> tuple[dict, list[str]]:
    """content.theme → (全部颜色变量, 配色说明)。正式报告必须给出官网出处与品牌主色。"""
    theme = dict(theme or {})
    if theme.get("draft"):
        return {}, ["配色：草稿底色，未取自品牌官网，不得作为交付件。"]
    source = theme.get("source") or {}
    if not (source.get("page") and theme.get("primary")):
        raise ValueError("缺少品牌配色：content.theme 需要 primary（品牌主色）和 source.page（取色的官网页面），"
                         "可先用 brand_palette.py 从官网提取；仅内部草稿可写 \"theme\": {\"draft\": true}")
    for key in ("primary", "accent", "dark"):
        if theme.get(key) and not HEXCOL.fullmatch(theme[key]):
            raise ValueError(f"content.theme.{key} 需为 #rrggbb：{theme[key]}")
    tokens = derive_theme(theme["primary"], theme.get("accent"), theme.get("dark"))
    unknown = set(theme.get("overrides") or {}) - set(TOKENS)
    if unknown:
        raise ValueError(f"content.theme.overrides 不支持：{sorted(unknown)}；可用 {list(TOKENS)}")
    for key, value in (theme.get("overrides") or {}).items():
        if not HEXCOL.fullmatch(value):
            raise ValueError(f"content.theme.overrides.{key} 需为 #rrggbb：{value}")
        tokens[key] = value.lower()
    failed = []
    for fg, bg, ratio, use in CONTRAST_PAIRS:
        a, b = tokens.get(fg, fg), tokens.get(bg, bg)
        if contrast(a, b) < ratio:
            failed.append(f"{use} {a} / {b} = {contrast(a, b):.2f}（需 ≥ {ratio}）")
    if failed:
        raise ValueError("品牌配色对比度不足：" + "；".join(failed))
    for key in ("serif", "sans", "num"):
        stack = (theme.get("fonts") or {}).get(key)
        if stack:
            if not FONT_STACK.fullmatch(stack):
                raise ValueError(f"content.theme.fonts.{key} 只能写字体名称：{stack}")
            tokens[key] = stack
    note = f"配色：取自{source['page']}（{source.get('checked_on') or '日期未记'}），主色 {theme['primary']}"
    note += f"、强调色 {theme['accent']}" if theme.get("accent") else "，强调色同主色"
    if source.get("basis"):
        note += f"；{source['basis']}"
    return tokens, [note + "。"]


# ── 数据层 ────────────────────────────────────────────────────────────────

def build_data(results: dict) -> dict:
    """results.json → 页面所需的全部实测数据。只读 results，不读内容层。"""
    meta = results.get("meta") or {}
    focus = meta["brand"]
    brands = [focus] + [b for b in results.get("competitors") or [] if b != focus]
    plats = meta.get("platforms") or []
    total_w = sum(float(p.get("weight") or 0) for p in plats)
    platforms = [{"id": p["tag"], "name": p.get("label") or p["tag"],
                  "weight": (float(p.get("weight") or 0) / total_w) if total_w else 1 / len(plats),
                  "webSearch": bool(p.get("web_search"))} for p in plats]
    weight = {p["id"]: p["weight"] for p in platforms}

    questions = {q["id"]: q for q in results.get("questions") or []}
    natural = {qid for qid, q in questions.items() if (q.get("tier") or "L2") in NATURAL_TIERS}
    named = [qid for qid in questions if qid not in natural]
    responses = [r for r in results.get("responses") or [] if r.get("platform_tag") in weight]
    nat_resp = [r for r in responses if r.get("question_id") in natural]

    # (题, 平台) → [回答数, {品牌: 提及数}, {品牌: 首推数}]
    cell = defaultdict(lambda: [0, Counter(), Counter()])
    for r in nat_resp:
        slot = cell[r["question_id"], r["platform_tag"]]
        order = [b for b in r.get("brand_order") or [] if b in brands]
        slot[0] += 1
        for b in order:
            slot[1][b] += 1
        if order:
            slot[2][order[0]] += 1

    def weighted(qids, brand, key):
        """按平台权重汇总：Σ 权重 × (该平台计数 / 该平台回答数)。"""
        idx = 1 if key == "mention" else 2
        total = 0.0
        for p in platforms:
            n = sum(cell[q, p["id"]][0] for q in qids)
            if n:
                total += p["weight"] * sum(cell[q, p["id"]][idx][brand] for q in qids) / n
        return 100 * total

    # 品类、场景按题目字段 track / intent 归组（缺省时退回 persona）
    def group(field, fallback):
        out = defaultdict(list)
        for qid in sorted(natural):
            q = questions[qid]
            out[q.get(field) or q.get(fallback) or "未分组"].append(qid)
        return out

    cats = group("track", "persona")
    scens = group("intent", "persona")

    def leader(qids, key):
        return max(brands, key=lambda b: (weighted(qids, b, key), weighted(qids, b, "mention")))

    categories = []
    for name, qids in cats.items():
        rates = {b: weighted(qids, b, "mention") for b in brands}
        peer = max((b for b in brands if b != focus), key=lambda b: rates[b], default=focus)
        categories.append({"name": name, "n": len(qids),
                           "mention": round(rates[focus], 1), "first": round(weighted(qids, focus, "first"), 1),
                           "zero": sum(weighted([q], focus, "mention") == 0 for q in qids),
                           "rank": 1 + sum(rates[b] > rates[focus] for b in brands),
                           "peer": peer, "peerMention": round(rates[peer], 1)})
    categories.sort(key=lambda c: (-c["mention"], -c["first"], c["name"]))
    cat_order = {c["name"]: i for i, c in enumerate(categories)}

    scenarios = []
    for name, qids in scens.items():
        rates = {b: weighted(qids, b, "mention") for b in brands}
        scenarios.append({"name": name, "n": len(qids), "mention": round(rates[focus], 1),
                          "first": round(weighted(qids, focus, "first"), 1),
                          "rank": 1 + sum(rates[b] > rates[focus] for b in brands)})
    scenarios.sort(key=lambda s: -s["n"])

    question_rows = []
    for qid in sorted(natural, key=lambda q: (cat_order[questions[q].get("track") or questions[q].get("persona") or "未分组"], q)):
        q = questions[qid]
        top = leader([qid], "first")
        top_first = weighted([qid], top, "first")
        rival = max((b for b in brands if b != focus), key=lambda b: weighted([qid], b, "mention"), default=focus)
        question_rows.append({"id": qid, "text": q.get("text", ""),
                              "category": q.get("track") or q.get("persona") or "未分组",
                              "scenario": q.get("intent") or q.get("persona") or "",
                              "mention": round(weighted([qid], focus, "mention"), 1),
                              "first": round(weighted([qid], focus, "first"), 1),
                              "top": top if top_first > 0 else "—",
                              "platformsMentioning": sum(cell[qid, p["id"]][1][focus] > 0 for p in platforms),
                              "rival": rival, "rivalMention": round(weighted([qid], rival, "mention"), 1),
                              "rivalPlatforms": sum(cell[qid, p["id"]][1][rival] > 0 for p in platforms)})

    # 品牌总表：提及/首推按平台加权；有效推荐率与综合分走流水线写死口径
    metrics = results.get("metrics") or {}
    natural_metrics = metrics.get("natural") or {}
    nat_view = natural_metrics.get("weighted")
    if not nat_view and named:
        natural_questions = [dict(questions[qid], tier=questions[qid].get("tier") or "L2")
                             for qid in questions if qid in natural]
        subjects = {brand: [] for brand in brands}
        subjects[focus] = meta.get("aliases") or []
        scores = defaultdict(list)
        scores[focus] = [s for s in results.get("scores") or [] if s.get("subject") in (None, focus)]
        for score in results.get("competitor_scores") or []:
            scores[score["subject"]].append(score)
        recalculated = blend_natural(natural_questions, nat_resp, scores, subjects, plats,
                                     natural_metrics.get("tier_weights")) or {}
        nat_view = recalculated.get("weighted")
    elif not nat_view:
        nat_view = metrics.get("weighted")
    nat_view = nat_view or {}
    outcomes = ((metrics.get("outcomes") or {}).get("natural")) or {}
    all_q = sorted(natural)
    brand_rows = []
    for b in brands:
        o = outcomes.get(b) or {}
        eff = (o.get("提及·推荐", 0) / o["n"]) if o.get("n") else None
        score = _score(nat_view.get(b) or {}, eff)[0]
        brand_rows.append({"name": b, "score": score, "mention": round(weighted(all_q, b, "mention"), 1),
                           "first": round(weighted(all_q, b, "first"), 1),
                           "effective": round(100 * eff, 1) if eff is not None else None})
    brand_rows.sort(key=lambda r: (-r["score"], -r["mention"]))
    for i, r in enumerate(brand_rows, 1):
        r["rank"] = i

    # 品牌 × 平台矩阵（全部 + 各品类），保留原始计数，网页上可悬停核对
    scopes = {}
    for scope, qids in [(ALL_SCOPE, all_q)] + [(c["name"], cats[c["name"]]) for c in categories]:
        rows = {}
        for b in brands:
            cells = {}
            for p in platforms:
                n = sum(cell[q, p["id"]][0] for q in qids)
                m = sum(cell[q, p["id"]][1][b] for q in qids)
                f = sum(cell[q, p["id"]][2][b] for q in qids)
                cells[p["id"]] = {"n": n, "mentionCount": m, "firstCount": f,
                                  "mention": round(100 * m / n, 1) if n else 0.0,
                                  "first": round(100 * f / n, 1) if n else 0.0}
            rows[b] = {"weighted": {"mention": round(weighted(qids, b, "mention"), 1),
                                    "first": round(weighted(qids, b, "first"), 1)},
                       "platforms": cells}
        n_max = max((rows[focus]["platforms"][p["id"]]["n"] for p in platforms), default=0)
        scopes[scope] = {"n": n_max, "questions": len(qids), "brands": rows}

    # 网页引用：只统计自然回答的最终引用
    domains = defaultdict(lambda: {"citations": 0, "answers": set(), "mentions": set()})
    total_citations = 0
    for r in nat_resp:
        for c in r.get("citations") or []:
            d = _domain((c or {}).get("url") or "")
            if not d:
                continue
            total_citations += 1
            slot = domains[d]
            slot["citations"] += 1
            slot["answers"].add(r["id"])
            if focus in (r.get("brand_order") or []):
                slot["mentions"].add(r["id"])
    domain_rows = sorted(({"name": d, "citations": v["citations"], "answers": len(v["answers"]),
                           "mentions": len(v["mentions"])} for d, v in domains.items()),
                         key=lambda x: (-x["citations"], x["name"]))

    day, window = _window(meta)
    samples = max((int(p.get("samples") or 1) for p in plats), default=1)
    return {
        "brand": focus, "brands": brand_rows, "platforms": platforms, "categories": categories,
        "scenarios": scenarios, "questions": question_rows,
        "matrix": {"brands": brands, "platforms": [{k: p[k] for k in ("id", "name", "weight")} for p in platforms],
                   "scopes": scopes},
        "sources": {"totalCitations": total_citations, "domains": domain_rows},
        "summary": {"questions": len(natural), "answers": len(nat_resp), "named": len(named),
                    "namedAnswers": len(responses) - len(nat_resp), "zero": sum(q["mention"] == 0 for q in question_rows),
                    "samples": samples, "date": day, "window": window,
                    "webSearch": all(p["webSearch"] for p in platforms)},
    }


# ── 内容层 ────────────────────────────────────────────────────────────────

def _asset(base: Path | None, rel: str) -> Path:
    path = Path(rel)
    return path if path.is_absolute() else (base or Path.cwd()) / path


def _geo_service_defaults(data: dict, targets: dict, category_label: str, official: list[str]) -> dict:
    """Turn this batch's natural questions, citations and targets into a prospective service plan."""
    questions = sorted(data["questions"], key=lambda q: (q["mention"], q["id"]))
    examples = {}
    for q in questions:
        if q["text"]:
            examples.setdefault(q["category"], q["text"])
        if len(examples) == 2:
            break
    topics = "按用户做决定时要了解的问题选题。"
    if examples:
        topics += "本批可先写" + "、".join(f"「{q}」" for q in examples.values()) + "。"

    official_sites = {_domain("https://" + host) for host in official}
    domains = [d for d in data["sources"]["domains"] if d["name"] not in official_sites]
    domains.sort(key=lambda d: (-d["answers"], -d["citations"], d["name"]))
    channels = "按读者和文章主题评估适合发布的内容平台与问答社区。"
    if domains:
        cited = "，".join(f"{d['answers']} 份引用过 {d['name']}" for d in domains[:2])
        channels = f"本轮自然回答中，{cited}。先看这些站点的读者和投稿条件，再选择适合发文的平台。"

    goals = {}
    for name, target in targets.items():
        goals.setdefault(_target_text(target), []).append(name)
    if len(goals) == 1:
        goal_text = f"本批各{category_label}的自然提及率目标均为 **{next(iter(goals))}**。"
    elif goals:
        group_goals = "。".join(
            f"{'、'.join(f'「{name}」' for name in names)}的目标为 **{value}**"
            for value, names in goals.items()
        )
        goal_text = f"按{category_label}核对自然提及率目标。{group_goals}。"
    else:
        goal_text = "先确定待测自然问题及各组的提及率目标。"
    if questions:
        goal_text += " 发布后，沿用本批自然题、平台和权重复测，逐组核对达标情况。"
    intro = ("本轮不点名品牌时，{{brand}}的加权提及率为 **{{mention}}%**。"
             if questions else "可先从用户咨询中整理一批不点名品牌的问题，建立自然提及率基线。")
    return {
        "kicker": "服务方案",
        "headline": "用户向 AI 提问时，\n让更多回答提到{{brand}}。",
        "intro": intro + "围绕用户关心的问题撰写文章、在多个平台发布，让 AI 有据可引，也让读者看懂品牌能解决什么问题。",
        "lines": [
            {"id": "official-site", "title": "围绕原题策划和撰写文章",
             "paragraphs": [{"lead": "选题", "text": topics},
                            {"lead": "写作", "text": "先给出判断方法，再用品牌确认的产品资料、服务说明或真实案例举例，写清适用条件。"}],
             "deliverable": "按原题整理的选题清单、文章成稿和事实出处。"},
            {"id": "third-party", "title": "按渠道发布，跟踪 AI 引用",
             "paragraphs": [{"lead": "选渠道", "text": channels},
                            {"lead": "发布", "text": "把同一问题写成适合各平台的指南、问答或案例。记录文章链接，再看复测回答是否引用了该篇原文。"}],
             "deliverable": "发布平台、文章链接、发布日期和对应原题。"},
        ],
        "goal_reference": goal_text,
    }


def _review_path(categories: dict, key: str) -> str | None:
    if key not in categories:
        return None
    settings = categories[key]
    if not isinstance(settings, dict) or not isinstance(settings.get("path"), str) or not settings["path"].strip():
        raise ValueError(f"需要本批复核文件 categories.{key}.path")
    return settings["path"]


def asset_paths(content: dict | None, base_dir: Path | None) -> list[Path]:
    """内容层引用的本地文件（标志、首屏图、附件）。供调用方做项目隔离检查。"""
    c = content or {}
    rels = [(c.get("logo") or {}).get("path"), (c.get("hero") or {}).get("image"),
            (c.get("attachment") or {}).get("path"), (c.get("answer_review") or {}).get("path")]
    rels.extend(_review_path(c.get("categories") or {}, key) for key in ("question_leaders", "competitor_review"))
    return [_asset(base_dir, r).resolve() for r in rels if r]


def _data_uri(path: Path) -> str:
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def _apply_ranking(data: dict, ranking: dict) -> None:
    """content.ranking：沿用外部报告的综合分（须写明 source）。只替换给出的字段。"""
    if not ranking.get("source"):
        raise ValueError("content.ranking 必须写明 source（综合分出处）")
    rows = {r["name"]: r for r in ranking.get("rows") or []}
    measured = {b["name"] for b in data["brands"]}
    if set(rows) != measured:
        raise ValueError(f"content.ranking 的品牌与实测品牌不一致：多 {sorted(set(rows) - measured)}，缺 {sorted(measured - set(rows))}")
    for b in data["brands"]:
        for key in ("score", "mention", "first", "effective", "rank"):
            if key in rows[b["name"]]:
                b[key] = rows[b["name"]][key]
    data["brands"].sort(key=lambda r: (r.get("rank") or 999, -r["score"]))
    for i, b in enumerate(data["brands"], 1):
        b["rank"] = b.get("rank") or i


def _finding_evidence(findings, results, platforms, rich, plain, has_review, scoped):
    evidence_by_scope = defaultdict(list)
    examples = findings.get("evidence") or []
    if not examples:
        return evidence_by_scope
    responses = {r["id"]: r for r in results.get("responses") or []}
    questions = {q["id"]: q for q in results["questions"]}
    platform_names = {p["id"]: p["name"] for p in platforms}
    for evidence in examples:
        rid = evidence["response_id"]
        response = responses.get(rid)
        if response is None or evidence["quote"] not in response.get("answer_text", ""):
            raise ValueError(f"典型证据与本批原始回答不匹配：{rid}")
        question = questions[response["question_id"]]
        platform_id = response["platform_tag"]
        platform_name = plain(platform_names[platform_id])
        button_text = "详细回答" if scoped else "查看这份完整回答"
        button = (
            f'<button type="button" class="evidence-read" data-answer-review-open data-qid="{plain(question["id"])}" '
            f'data-pid="{plain(platform_id)}">{button_text}</button>'
        ) if has_review else ""
        if scoped:
            scope = "natural" if (question.get("tier") or "L2") in NATURAL_TIERS else "brand"
            answer_summary = rich(evidence.get("summary") or evidence.get("takeaway") or evidence["analysis"])
            evidence_by_scope[scope].append(
                '<div class="finding-evidence"><div class="finding-evidence-meta">'
                '<p class="finding-evidence-label">问题</p>'
                f'<p class="finding-evidence-source">{platform_name}</p></div>'
                f'<h5 class="finding-evidence-question">{escape(question["text"])}</h5>'
                '<div class="finding-evidence-answer"><p class="finding-evidence-label">回答摘要</p>'
                f'<p class="finding-evidence-summary">{answer_summary}</p></div>{button}</div>'
            )
        else:
            question_text = plain(question["text"])
            label = plain(evidence.get("label") or "") or question_text
            quote = f'<blockquote>{rich(evidence["quote"])}</blockquote>'
            evidence_by_scope[None].append(
                f'<article class="finding-evidence"><p class="case-category">{label} · {platform_name}</p>'
                f'<h4>{question_text}</h4>{quote}<p>{rich(evidence["analysis"])}</p>{button}</article>'
            )
    return evidence_by_scope


def _scoped_findings(findings, evidence, summary, rich, plain):
    conclusions = defaultdict(list)
    for conclusion in findings["conclusions"]:
        label = conclusion.get("label")
        metrics = "".join(
            f'<div class="finding-metric"><dt>{plain(metric["label"])}</dt><dd>{plain(metric["value"])}</dd></div>'
            for metric in conclusion.get("metrics") or []
        )
        conclusions[conclusion["scope"]].append(
            '<div class="finding-conclusion">'
            + (f'<p class="case-category">{plain(label)}</p>' if label else "")
            + f'<h4>{rich(conclusion["title"])}</h4>'
            + (f'<dl class="finding-metrics">{metrics}</dl>' if metrics else "")
            + f'<p class="finding-text">{rich(conclusion["text"])}</p></div>'
        )
    scopes = (
        ("natural", "产品发现", "自然题", summary["questions"], summary["answers"]),
        ("brand", "品牌发现", "点名题", summary["named"], summary["namedAnswers"]),
    )
    panels = []
    for scope, title, label, questions, answers in scopes:
        if not conclusions[scope]:
            continue
        examples = "".join(evidence[scope])
        panels.append(
            f'<article class="finding-panel" data-finding-scope="{scope}" aria-labelledby="finding-{scope}-title">'
            f'<header><h3 id="finding-{scope}-title">{title}</h3>'
            f'<p class="finding-sample">{label} · {questions:,} 道 · {answers:,} 份回答</p></header>'
            + "".join(conclusions[scope])
            + (f'<div class="finding-panel-evidence"><h4>典型回答</h4>{examples}</div>' if examples else "")
            + '</article>'
        )
    lead = findings.get("lead")
    headline = findings.get("headline") or "品牌在 AI 回答中的表现"
    layout = ' data-layout="stacked"' if findings.get("layout") == "stacked" else ""
    return (
        '<section id="findings" class="section-inner block findings" aria-labelledby="findings-title">'
        f'<div class="finding-lead"><p class="overline">监测发现</p><h2 id="findings-title">{rich(headline)}</h2>'
        + (f'<p class="findings-intro">{rich(lead)}</p>' if lead else "")
        + f'</div><div class="finding-panels"{layout}>'
        + "".join(panels) + '</div></section>'
    )


def _ranking_examples(results, expanded_examples):
    """Use rated natural answers before verified examples from an expanded cohort."""
    natural_ids = {q["id"] for q in results["questions"] if (q.get("tier") or "L2") in NATURAL_TIERS}
    platforms = {p["tag"]: p.get("weight") or 0 for p in results["meta"]["platforms"]}
    answers = {a["id"]: a for a in results["responses"]
               if a["question_id"] in natural_ids and a["platform_tag"] in platforms}
    primary = results["meta"]["brand"]
    scored = [(score.get("subject") or primary, score) for score in results.get("scores") or []]
    scored.extend((score.get("subject"), score) for score in results.get("competitor_scores") or [])
    best = {}
    for brand, score in scored:
        answer = answers.get(score.get("response_id"))
        value = score.get("recommend_value")
        if not answer or type(value) not in (int, float) or not 0 <= value <= 1:
            continue
        order = answer.get("brand_order") or []
        if brand not in order:
            continue
        quote = score.get("evidence_quote") or ""
        key = (value, isinstance(quote, str) and bool(quote.strip()) and quote in answer["answer_text"],
               -order.index(brand), platforms[answer["platform_tag"]])
        if brand not in best or key > best[brand][0]:
            best[brand] = key, answer
    return {**expanded_examples, **{brand: answer for brand, (_, answer) in best.items()}}


def render(results: dict, content: dict | None = None, base_dir: Path | str | None = None, *, results_sha256: str | None = None) -> str:
    from .report_reader_contract import resolve_content
    c = resolve_content(results, content)
    base = Path(base_dir) if base_dir else None
    scope_path = _review_path(c.get("categories") or {}, "competitor_review")
    if scope_path:
        from .report_reader_competitors import expand_results
        if c.get("ranking"):
            raise ValueError("外部综合分与本批扩展竞品复核只能选一种")
        verified = json.loads(_asset(base, scope_path).read_text(encoding="utf-8"))
        projected, scope = expand_results(results, verified, results_sha256)
        data = build_data(projected)
        data["comparison"] = scope
    else:
        data = build_data(results)
    if c.get("ranking"):
        _apply_ranking(data, c["ranking"])
    s = data["summary"]
    brand = c.get("brand_display") or data["brand"]
    focus = data["brand"]
    labels = {**DEFAULT_LABELS, **(c.get("labels") or {})}
    cat, scen, qn, an = labels["category"], labels["scenario"], labels["questionNoun"], labels["answerNoun"]
    P, Q, B = len(data["platforms"]), s["questions"], len(data["brands"])
    Pc = _cn(P)
    me = next(b for b in data["brands"] if b["name"] == focus)
    others = [b for b in data["brands"] if b["name"] != focus]
    top = data["brands"][0]
    peer = max(others, key=lambda b: b["mention"]) if others else me

    official = [d.lower() for d in ((c.get("sources") or {}).get("official_domains") or [])]
    official_n = sum(d["citations"] for d in data["sources"]["domains"]
                     if any(d["name"] == o or d["name"].endswith("." + o) for o in official))
    data["sources"]["officialCitations"] = official_n if official else None

    targets = (c.get("categories") or {}).get("targets") or {}
    unknown = set(targets) - {x["name"] for x in data["categories"]}
    if unknown:
        raise ValueError(f"content.categories.targets 含本批没有的{cat}：{sorted(unknown)}")

    facts = {"brand": brand, "mention": f"{me['mention']:.1f}", "first": f"{me['first']:.1f}",
             "rank": me["rank"], "score": f"{me['score']:.1f}", "brands": B, "platforms": P, "platforms_cn": Pc,
             "questions": Q, "answers": s["answers"], "zero": s["zero"], "date": s["date"],
             "categories": len(data["categories"]), "leader": top["name"], "leader_score": f"{top['score']:.1f}",
             "peer": peer["name"], "peer_mention": f"{peer['mention']:.1f}",
             "citations": f"{data['sources']['totalCitations']:,}", "official": official_n,
             "named": s["named"], "named_answers": s["namedAnswers"]}
    R = lambda text: _rich(text, facts)  # noqa: E731
    E = lambda text: escape(_fill(text, facts))  # noqa: E731

    review_html = ""
    review_settings = c.get("answer_review") or {}
    review_headline = _fill(review_settings["headline"], facts) if review_settings.get("headline") else None
    review_options = {"headline": review_headline, "layout": review_settings.get("layout", "tabs"),
                      "cognition_summaries": review_settings.get("cognition_summaries"),
                      "brand_summaries": review_settings.get("brand_summaries")}
    if review_settings.get("path"):
        from .report_reader_evidence import render_answer_review
        review = json.loads(_asset(base, review_settings["path"]).read_text(encoding="utf-8"))
        review_html = render_answer_review(results, review, focus, **review_options)
    elif review_settings.get("source") == "results":
        from .report_reader_evidence import build_review_data, render_answer_review
        review = build_review_data(results, review_settings.get("brand_evaluation_ids"),
                                   review_settings.get("brand_cognition_ids"))
        review_html = render_answer_review(results, review, focus, **review_options)

    # 主题色
    tokens, theme_notes = resolve_theme(c.get("theme"))
    theme_css = (":root{" + "".join(f"--{k.replace('_', '-')}:{v};" for k, v in tokens.items()) + "}") if tokens else ""

    # 页眉与首屏
    # 品牌标志必须用该品牌自己的官方标志（与页面内容放在一起，并登记出处）；
    # 只有显式写 "logo": {"draft_wordmark": true} 的内部草稿才允许用文字占位。
    logo = c.get("logo") or {}
    if logo.get("path"):
        mark = (f'<img src="{_data_uri(_asset(base, logo["path"]))}" alt="{E(logo.get("alt") or brand)}" '
                f'width="{int(logo.get("width", 124))}" height="{int(logo.get("height", 35))}">')
    elif logo.get("draft_wordmark"):
        mark = f'<span class="mast-wordmark">{E(brand)}</span>'
    else:
        raise ValueError(f"缺少{brand}自己的品牌标志：在 content.logo.path 指向品牌官方标志文件；"
                         "仅内部草稿可写 \"logo\": {\"draft_wordmark\": true} 用文字占位")
    hero = c.get("hero") or {}
    title = c.get("title") or f"{brand} · AI 可见度检测报告"
    description = c.get("description") or f"查看真实{qn}，对照{cat}提及率与品牌综合排名，了解 GEO 优化与同题复测方案。"
    lines = hero.get("title_lines") or [brand, "AI 可见度检测报告"]
    deck = hero.get("deck") or f"消费者直接问 AI 该怎么选时，哪些回答会提到{brand}？"
    deck_html = R(deck).replace("<br>", '<br class="desk">')
    date_dot = s["date"].replace("-", ".")
    art = ""
    if hero.get("image"):
        art = (f'<img class="hero-art" src="{_data_uri(_asset(base, hero["image"]))}" alt="" width="1366" height="500">'
               '<div class="hero-shade"></div>')

    sections = []  # (id, 导航文字)
    service = c.get("service", {})
    delivery = c.get("delivery", {})
    show_service = service is not False
    show_delivery = delivery is not False
    sections.append(("findings", "监测发现"))
    if review_html:
        sections.append(("answer-review", "完整问答"))
    sections.append(("categories", f"{cat}机会"))
    if show_service:
        sections.append(("service", "服务方案"))
    if show_delivery:
        sections.append(("delivery", "执行与验收"))
    nav = "".join(f'<a href="#{i}">{escape(t)}</a>' for i, t in sections)

    cc = c.get("categories") or {}
    leader_path = _review_path(cc, "question_leaders")
    reviewed = json.loads(_asset(base, leader_path).read_text(encoding="utf-8")) if leader_path else {}
    frequency_view = reviewed.get("mode") == "mention-frequency"
    if frequency_view and results_sha256 and reviewed.get("source_sha256") and reviewed["source_sha256"] != results_sha256:
        raise ValueError("逐题推荐 source_sha256 与本批结果文件不一致")
    comparison = data.get("comparison")
    modern_view = frequency_view or bool(comparison)
    first_label = "首推率"
    # 三个头条指标
    stats = c.get("stats") or {}
    if top["name"] == focus and len(data["brands"]) > 1:
        rank_note = f"综合分 {me['score']:.1f}，高于第二名{data['brands'][1]['name']}的 {data['brands'][1]['score']:.1f} 分"
    else:
        rank_note = f"综合分 {me['score']:.1f}，{top['name']}以 {top['score']:.1f} 分居首"
    first_note = f"自然题里，AI 在 {B} 个受测品牌中最先提到{brand}的频率"
    if comparison:
        rank_note = (f"综合分 {me['score']:.1f}" if stats.get("comparison_preview")
                     else f"按本轮 {B} 个品牌比较，综合分 {me['score']:.1f}")
    else:
        first_note = stats.get("first_note") or first_note
        rank_note = stats.get("rank_note") or rank_note
    statline = (
        f'<div><dt>品牌提及率</dt><dd>{me["mention"]:.1f}<small>%</small></dd><p>{E(stats.get("mention_note") or f"自然题里，AI 提到{brand}的频率")}</p></div>'
        f'<div><dt>品牌{first_label}</dt><dd>{me["first"]:.1f}<small>%</small></dd><p>{E(first_note)}</p></div>'
        f'<div><dt>综合排名</dt><dd>{me["rank"]} <small>/ {B}</small></dd><p>{E(rank_note)}</p>')
    if comparison and stats.get("comparison_preview"):
        examples = [b["name"] for b in data["brands"] if b["name"] in comparison["added"]][:3]
        if examples:
            statline += f'<p class="stat-comparison">新增品牌包括 {E("、".join(examples))}。</p>'
    statline += '</div>'
    stat_note = stats.get("note") or f"{Q} 道不点名{qn} · {P} 个平台 · {s['answers']:,} 份回答"

    # 监测发现
    fnd = c.get("findings") or {}
    scoped_findings = c.get("schema") == 2
    finding_evidence = _finding_evidence(fnd, results, data["platforms"], R, E, bool(review_html), scoped_findings)
    if scoped_findings:
        findings = _scoped_findings(fnd, finding_evidence, s, R, E)
    else:
        if s["zero"]:
            headline = f"有 {s['zero']} 道{qn}，\n{Pc}个平台都没提到{brand}。"
        else:
            headline = f"{Q} 道{qn}里，\n每道都至少有一个平台提到{brand}。"
        lead = f"在 {Q} 道不点名品牌的{qn}中，{brand}整体提及率为 **{me['mention']:.1f}%**"
        if peer["name"] != focus:
            lead += f"，{peer['name']}为 **{peer['mention']:.1f}%**"
        lead += "。"
        if official:
            lead += f"{data['sources']['totalCitations']:,} 次网页引用中，{official_n} 次来自{brand}官网。"
        cases = fnd.get("cases")
        if cases is None:  # 自动挑两道零提及题：不同品类、对照品牌出现最多
            picked, seen = [], set()
            pool = [q for q in data["questions"] if q["mention"] == 0]
            pool.sort(key=lambda q: (-q["rivalPlatforms"], -q["rivalMention"], q["id"]))
            for q in pool:
                if q["category"] in seen:
                    continue
                seen.add(q["category"])
                picked.append({"category": q["category"], "question": f"“{q['text']}”",
                               "proof": f"{Pc}个平台都没提到{brand}；{q['rival']}在其中{_cn(q['rivalPlatforms'])}个平台的回答里出现。"})
                if len(picked) == 2:
                    break
            cases = picked
        case_html = ""
        for case in cases:
            action = ""
            if case.get("action"):
                link = case.get("link") or {}
                more = (f'<a href="{escape(link["href"])}">{E(link["label"])} <span aria-hidden="true">↗</span></a>'
                        if link.get("href") else "")
                action = f'<div class="case-action"><p>{R(case["action"])}</p>{more}</div>'
            case_html += (f'<article class="case-sheet"><p class="case-category">{E(case.get("category", ""))}</p>'
                          f'<h3>{R(case.get("question", ""))}</h3><p class="case-proof">{R(case.get("proof", ""))}</p>{action}</article>')
        gaps_btn = (f'<button class="find-more" id="see-gaps" type="button">查看全部 {s["zero"]} 道{Pc}平台均未提及的原题 '
                    '<span aria-hidden="true">↓</span></button>') if s["zero"] and not review_html else ""
        conclusions_html = "".join(
            f'<article class="finding-conclusion"><p class="case-category">{E(conclusion.get("label", ""))}</p>'
            f'<h3>{R(conclusion["title"])}</h3><p>{R(conclusion["text"])}</p></article>'
            for conclusion in fnd.get("conclusions") or []
        )
        if conclusions_html:
            conclusions_html = f'<div class="finding-conclusions" aria-label="产品与品牌两方面结论">{conclusions_html}</div>'
        evidence_html = "".join(finding_evidence[None])
        if evidence_html:
            evidence_html = ('<div class="finding-evidence-block"><h3>典型回答与证据</h3>'
                             f'<div class="finding-evidence-list">{evidence_html}</div></div>')
        findings = (f'<section id="findings" class="section-inner block findings"><div class="finding-lead"><p class="overline">监测发现</p>'
                    f'<h2>{R(fnd.get("headline") or headline)}</h2><p>{R(fnd.get("lead") or lead)}</p></div>'
                    + conclusions_html + evidence_html
                    + (f'<div class="findings-pair">{case_html}</div>' if case_html else "") + gaps_btn + '</section>')

    # 品类表 + 综合排名
    top2 = [x["name"] for x in data["categories"][:2]]
    table_targets = targets if cc.get("show_targets", True) else {}
    cat_rows = []
    for x in data["categories"]:
        label = escape(x["name"], quote=True)
        goal = ""
        if table_targets:  # 只给了部分品类目标时，其余显示“—”
            target = table_targets.get(x["name"])
            target_text = _target_text(target)
            goal = (f'<td class="ct-goal-cell">{escape(target_text)}</td>' if x["name"] in table_targets
                    else '<td class="ct-goal-cell">—</td>')
        if not review_html:
            label = (f'<button type="button" class="category-link" data-category="{label}" '
                     f'aria-label="查看{label}的{x["n"]}道{escape(qn)}">{label}</button>')
        cat_rows.append(f'<tr><th scope="row">{label}</th>'
                        f'<td>{_pct1(x["mention"])}</td><td>{_pct1(x["first"])}</td>{goal}</tr>')
    focus_cls = ' class="focus-brand"'
    rank_rows = []
    rank_examples = _ranking_examples(results, (comparison or {}).get("examples", {})) if review_html else {}
    for b in data["brands"]:
        mention = f'<td class="ct-number">{_pct1(b["mention"])}</td>' if modern_view else ""
        source_button = ""
        if example := rank_examples.get(b["name"]):
            question, platform = example["question_id"], example["platform_tag"]
            brand_label = escape(b["name"])
            source_button = (
                f'<button type="button" class="ct-brand-evidence" data-answer-review-open '
                f'data-qid="{escape(question)}" data-pid="{escape(platform)}" '
                f'data-review-brand="{brand_label}" aria-label="查看{brand_label}的典型回答">'
                '典型回答 <span aria-hidden="true">↗</span></button>'
            )
        rank_rows.append(f'<tr{focus_cls if b["name"] == focus else ""}><td>{b["rank"]}</td>'
                         f'<th scope="row">{escape(b["name"])}{source_button}</th>{mention}<td>{b["score"]:.1f}</td></tr>')
    cat_note = cc.get("note") or (f"提及率与{first_label}按{Pc}个平台加权" + ("，目标列供后续同题复测对照" if table_targets else "")
                                  + ("。" if review_html else f"。点选{cat}可查看对应的原题。"))
    ranking = c.get("ranking") or {}
    engine_note = f"综合分满分 100 分，品牌提及占 {W_MIND:.0f}%，推荐位次和有效推荐各占 {W_RANK:.0f}%。"
    rank_note_txt = ranking.get("note") or engine_note
    goal_col = '<col class="ct-col-goal">' if table_targets else ""
    goal_head = '<th scope="col" class="ct-goal-cell">目标提及率</th>' if table_targets else ""
    leaders_html = ""
    if leader_path:
        from .report_reader_leaders import render_question_leaders
        leaders_html = render_question_leaders(results, reviewed, cat)
    cat_detail = rank_detail = rank_col = rank_heading = ""
    if modern_view:
        rate_summary = f'{top2[0]}的{brand}提及率为 {_pct1(data["categories"][0]["mention"])}。' if top2 else ""
        custom_target = f'目标依据为{R(cc["target_source"])}。' if table_targets and cc.get("target_policy") == "custom" else ""
        cat_detail = (f'<details class="reader-method"><summary>{"提及率与服务目标如何计算？" if table_targets else "提及率与首推率如何计算？"}</summary><p>'
                      f'{R(cat_note)} {custom_target}'
                      f'首推率统计每份自然回答中最先出现的受测品牌，比较范围共 {B} 家。</p></details>')
        cat_note = rate_summary
        range_note = f'比较范围为本批 {B} 个受测品牌，共 {s["answers"]} 份自然回答。'
        if comparison:
            added_names = "、".join(escape(b) for b in comparison["added"])
            if comparison["selection"]:
                range_note += escape(comparison["selection"]) + " "
            range_note += (f'本次增补{added_names}。榜单品牌共出现在 {comparison["covered_questions"]} 道自然题的'
                           f' {comparison["covered_answers"]} 份回答中。')
        rank_detail = (f'<details class="reader-method"><summary>榜单范围与评分方法</summary>'
                       f'<p>{range_note}{R(rank_note_txt)}</p></details>')
        rank_note_txt = (f'{top["name"]}排名第一。{brand}位列第 {me["rank"]}，综合分 {me["score"]:.1f}。'
                         if focus != top["name"] else f'{brand}位列第 {me["rank"]}，综合分 {me["score"]:.1f}。')
        rank_col = '<col class="ct-col-mention">'
        rank_heading = '<th scope="col" class="ct-number">提及率</th>'
    cat_links = ('' if review_html or leaders_html else
                 '<a class="ct-rank-jump" href="#ct-rank-title">跳至品牌综合排名 ↓</a>')
    categories_html = f'''<section id="categories" class="ct-section" aria-labelledby="ct-title"><div class="section-inner block">
<p class="overline">{escape(cat)}机会</p><h2 id="ct-title">{R(cc.get("headline") or ("哪些问题更常提到" + brand + "？" if modern_view else "、".join(top2) + "的提及率最高"))}</h2>
{cat_links}<div class="ct-layout{" ct-reviewed" if leaders_html else ""}">
<div class="ct-panel"><h3 id="ct-cat-title">{len(data["categories"])} 个{escape(cat)}的现状{"与目标" if table_targets else ""}</h3>
<p class="ct-note" id="ct-cat-note">{R(cat_note)}</p>
<table id="category-table"{"" if table_targets else ' class="no-goal"'} aria-labelledby="ct-cat-title" aria-describedby="ct-cat-note">
<colgroup><col class="ct-col-name"><col class="ct-col-rate"><col class="ct-col-rate">{goal_col}</colgroup>
<thead><tr><th scope="col">{escape(cat)}</th><th scope="col">提及率</th><th scope="col">{first_label}</th>{goal_head}</tr></thead>
<tbody>{"".join(cat_rows)}</tbody></table>{cat_detail}</div>
{leaders_html}<div class="ct-panel"><h3 id="ct-rank-title">{B} 个品牌的综合排名</h3><p class="ct-note" id="ct-rank-note">{R(rank_note_txt)}</p>
<table id="ranking-table" aria-labelledby="ct-rank-title" aria-describedby="ct-rank-note">
<colgroup><col class="ct-col-rank"><col class="ct-col-brand">{rank_col}<col class="ct-col-score"></colgroup>
<thead><tr><th scope="col">名次</th><th scope="col">品牌</th>{rank_heading}<th scope="col">综合分</th></tr></thead><tbody>{"".join(rank_rows)}</tbody></table>{rank_detail}</div>
</div></div></section>'''

    # schema 2 从本批证据生成服务方案；历史内容沿用旧的缺省值。
    service_html = ""
    if show_service:
        sv = service or {}
        if c.get("schema") == 2:
            sv = {**_geo_service_defaults(data, targets, cat, official),
                  **{key: value for key, value in sv.items() if value}}
        lines_ = sv.get("lines") or [
            {"id": "official-site", "title": "官网优化",
             "paragraphs": [{"text": f"针对未被提到的{qn}，在官网对应{cat}页给出在售产品选款表，写清每款可支持的功效、适用需求和使用方法，并链接到相应单品。"},
                            {"text": "单品页统一正式品名、常用昵称和测试依据。品牌复核每项说法的依据后，再补入页面。"}],
             "deliverable": "官网页面修改清单、品类页与单品页改稿、上线核对记录。"},
            {"id": "third-party", "title": "第三方发文",
             "paragraphs": [{"text": f"围绕消费者的原话拟写选购文章，在相同使用条件下比较候选产品，把{brand}适合哪种需求、依据是什么写清楚。"},
                            {"text": "渠道优先选本轮 AI 引用过的站点。产品资料注明官网出处，试用感受注明使用条件。"}],
             "deliverable": "按原题整理的选题与稿件、发布渠道和链接、每篇对应的复测题。"}]
        blocks = ""
        for ln in lines_:
            paras = ""
            for p in ln.get("paragraphs") or []:
                if p.get("lead"):
                    paras += f'<p class="service-example"><strong>{E(p["lead"])}</strong>　{R(p["text"])}</p>'
                else:
                    paras += f'<p>{R(p["text"])}</p>'
            deliver = (f'<p class="service-deliverable"><strong>交付</strong><span>{R(ln["deliverable"])}</span></p>'
                       if ln.get("deliverable") else "")
            anchor = f' id="{escape(ln["id"], quote=True)}"' if ln.get("id") else ""
            blocks += f'<article{anchor} class="service-line"><h3>{E(ln["title"])}</h3>{paras}{deliver}</article>'
        goal_ref = sv.get("goal_reference")
        if not goal_ref:
            goal_ref = f"服务以提高{cat}提及率为目标。"
            if not (review_html or leaders_html):
                goal_ref += f"[查看 {len(data['categories'])} 个{cat}的基线" + ("与目标" if table_targets else "") + "](#category-table)。"
        service_html = (f'<section id="service" class="service-section" aria-labelledby="service-title"><div class="section-inner">'
                        f'<p class="section-kicker">{E(sv.get("kicker") or "服务方案")}</p>'
                        f'<h2 id="service-title">{R(sv.get("headline") or f"怎样让更多{an}提到{brand}？")}</h2>'
                        f'<p class="section-intro">{R(sv.get("intro") or "先优化官网，让每款产品的选购依据有出处。再围绕消费者的原话，在第三方媒体发布有据可查的选购文章。")}</p>'
                        f'<div class="service-lines{" three" if len(lines_) == 3 else ""}">{blocks}</div>'
                        f'<p class="service-goal-reference">{R(goal_ref)}</p></div></section>')

    delivery_html = ""
    if show_delivery:
        dv = delivery or {}
        steps = dv.get("steps")
        if not steps and c.get("schema") == 2:
            retest = (f"用相同的 {Q} 道自然题、{Pc}个平台和原平台权重复测。比较各{cat}的基线、复测值和目标，"
                      if Q else "先确定自然问题、受测平台和权重，测出基线并约定目标。内容发布后，沿用该口径复测，")
            steps = [
                {"period": "撰稿时", "title": "确认选题与依据",
                 "text": f"将原题、文章选题和{brand}可公开引用的资料逐项对应，核对名称、适用条件和案例。"},
                {"period": "发布后", "title": "核对各平台的文章",
                 "text": "按文章登记发布链接、日期及对应原题，核对读者看到的正文与核准稿件。"},
                {"period": "同题复测时", "title": "逐组验收自然提及率",
                 "text": retest + "核对新增提及是否指向正确的产品或服务，记录回答实际引用的文章。"}]
        steps = steps or [
            {"period": "上线时", "title": "核对页面与文章",
             "text": "记录官网改了哪页、第三方在哪天发了哪篇、分别回答哪道题。品牌团队可逐项查看原文与发布链接。"},
            {"period": "同题复测时", "title": "比较提及率变化",
             "text": f"沿用 {Q} 道{qn}、{Pc}个平台和原有权重，与 {s['date']} 的结果对照，列出整体及各{cat}提及率的百分点变化，并标出哪些题新增或失去提及。"},
            {"period": "复盘时", "title": "决定下一次改什么",
             "text": f"对仍然缺席的题，查看 AI 引用的页面，决定补哪条官网资料、改哪篇文章。{first_label}作辅助观察。"}]
        items = "".join(f'<li class="timeline-step"><span class="step-period">{E(st["period"])}</span>'
                        f'<div><h3>{E(st["title"])}</h3><p>{R(st["text"])}</p></div></li>' for st in steps)
        delivery_html = (f'<section id="delivery" class="delivery-section" aria-labelledby="delivery-title"><div class="section-inner">'
                         f'<p class="section-kicker">{E(dv.get("kicker") or "执行与验收")}</p>'
                         f'<h2 id="delivery-title">{R(dv.get("headline") or "内容上线后，哪些回答开始提到品牌？")}</h2>'
                         f'<div class="service-schedule"><ol class="service-timeline">{items}</ol></div></div></section>')

    # 数据附录
    data["sources"]["domains"] = data["sources"]["domains"][:30]
    att = c.get("attachment") or {}
    att_btn = att_data = ""
    if att.get("path"):
        apath = _asset(base, att["path"])
        mime = mimetypes.guess_type(apath.name)[0] or "application/octet-stream"
        att_btn = (f'<button class="pdf-button" type="button" id="download-attachment">{E(att.get("label") or "下载原始检测报告")} '
                   f'<span>{E(att.get("detail") or apath.suffix.lstrip(".").upper())} ↓</span></button>')
        att_data = (f'<script id="attachment-data" type="application/octet-stream" data-mime="{escape(mime)}" '
                    f'data-filename="{escape(att.get("filename") or apath.name, quote=True)}">'
                    f'{base64.b64encode(apath.read_bytes()).decode("ascii")}</script>')
    src = c.get("sources") or {}
    src_text = f"本轮共记录 {data['sources']['totalCitations']:,} 次网页引用"
    if official:
        src_text += f"，其中{brand}官方页面出现 {official_n} 次"
    src_paras = f"<p>{E(src_text + '。')}</p>" + "".join(f"<p>{R(t)}</p>" for t in src.get("notes") or [])
    if src.get("reference"):
        src_paras += f'<p class="fine">{R(src["reference"])}</p>'
    extra = c.get("extra_facts") or []
    extra_html = ("<div class=\"extra-facts\">" + "".join(f"<div><h4>{E(x['title'])}</h4><p>{R(x['text'])}</p></div>" for x in extra)
                  + "</div>") if extra else ""
    appendix_settings = c.get("appendix") or {}
    appendix_label = E(appendix_settings.get("label") or "数据附录")
    selected = appendix_settings.get("sections")
    claims = (c.get("claims") or []) if selected is None or "claims" in selected else []
    data["claims"] = [{"claim": _fill(x["claim"], facts), "check": _fill(x["check"], facts)} for x in claims]
    claims_html = (f'<details id="claims"><summary>{len(claims)} 处错误或待确认的产品说法</summary>'
                   '<div class="disclosure-body" id="claim-list"></div></details>') if claims else ""

    weights = "、".join(f"{p['name']} {100 * p['weight']:.1f}".rstrip("0").rstrip(".") + "%" for p in data["platforms"])
    method = [f"**检测范围**　{s['window'] or s['date']}。{len(data['categories'])} 个{cat}共 {Q} 道{qn}，每题在{Pc}个平台各测{_cn(s['samples'])}次。"
              + (f"另有 {s['named']} 道点名题、{s['namedAnswers']} 份回答，单独用于了解 AI 对品牌的认知与评价。" if s["named"] else ""),
              f"**平台权重**　{weights}" + ("，均开启联网检索。" if s["webSearch"] else "。"),
              f"**提及率与{first_label}**　每个平台均以全部自然回答为分母，跨平台汇总时按上述权重计算。提及率统计出现品牌的回答。{first_label}统计该品牌在 {B} 个受测品牌中最先出现的回答。有效推荐率统计自然回答中提及品牌且推荐值达到 0.6 的比例。",
              "**综合分**　" + (f"沿用{ranking['source']}的综合分。" if ranking
                              else f"满分 100，提及率占 {W_MIND:.0f}%、位次分占 {W_RANK:.0f}%、有效推荐率占 {W_WOM:.0f}%（流水线固定口径）。")
              + f"单题每平台采样{_cn(s['samples'])}次。这些数值描述本轮样本，复测时用同一题库、平台和权重比较。"
              f"{cat}表和平台图从原始计数计算，读数保留至多一位小数；附录单题取整。"]
    method += (c.get("method") or {}).get("extra") or []
    att_note = c.get("appendix_headline") or "回到原题，核对每个结论。"
    more = c.get("more_evidence") or {}
    scen_title = more.get("summary") or (f"{scen}" + ("与补充线索" if extra else "拆解"))
    scen_heading = more.get("heading") or f"{_cn(len(data['scenarios']))}类{scen}"
    appendix = f'''<section class="appendix" id="appendix" aria-labelledby="appendix-title"><div class="section-inner block"><div class="section-top"><div><p class="overline">{appendix_label}</p><h2 id="appendix-title">{R(att_note)}</h2></div>{att_btn}</div>
<details id="question-library"><summary>{Q} 道{escape(qn)}的逐题结果 <small>可按{escape(cat)}和关键词检索</small></summary><div class="disclosure-body"><div class="filters"><label>搜索问题<input id="q-search" type="search" placeholder="{E((c.get("labels") or {}).get("search_placeholder") or "输入关键词")}" autocomplete="off"></label><label>筛选{escape(cat)}<select id="q-category"><option value="">全部{escape(cat)}</option></select></label><label>提及情况<select id="q-state"><option value="">全部结果</option><option value="zero">{Pc}平台均未提及</option></select></label></div><p id="q-count" class="fine" role="status"></p><div id="q-rows" class="scroll-table"></div><div class="page-controls"><button id="q-prev" type="button">上一页</button><span id="q-page"></span><button id="q-next" type="button">下一页</button></div></div></details>
<details id="platform-details"><summary>按平台比较 {B} 个品牌，可切换{escape(cat)}</summary><div class="disclosure-body">
<figure class="mx-figure" aria-labelledby="mx-caption"><div class="mx-head"><h3 id="mx-caption">品牌 × 平台</h3><div class="mx-controls">
<label for="matrix-scope" class="mx-scope-label">查看{escape(cat)}<select id="matrix-scope"></select></label>
<div class="mx-switch" role="group" aria-label="图表指标"><button type="button" data-matrix-metric="mention" aria-pressed="true">提及率</button><button type="button" data-matrix-metric="first" aria-pressed="false">{first_label}</button></div></div></div>
<div class="mx-table-wrap"><table id="matrix-table" aria-describedby="mx-sample"><caption class="mx-sr" id="mx-table-title"></caption><thead></thead><tbody></tbody></table></div>
<div class="mx-foot"><p class="mx-scale"><span aria-hidden="true"></span>颜色越深，比例越高</p><button type="button" id="matrix-expand" aria-expanded="false" aria-controls="matrix-table"></button></div><p id="mx-sample"></p></figure>
<div class="mx-conclusion" aria-live="polite" aria-atomic="true"><div class="mx-result"><h3 id="mx-result-title"></h3><dl class="mx-kpis"><div><dt>提及率</dt><dd id="matrix-mention"></dd></div><div><dt>{first_label}</dt><dd id="matrix-first"></dd></div></dl><small>按{Pc}个平台的检测权重汇总</small></div>
<div class="mx-reading"><p id="mx-reading-text"></p><a href="#question-library" id="mx-questions"></a></div></div></div></details>
<details id="rank"><summary>各品牌的整体提及率、{first_label}与有效推荐率</summary><div class="disclosure-body"><p class="fine">按{"原报告" if ranking else ""}综合分排列。提及率、{first_label}的分母都是全部自然回答。</p><div class="scroll-table" id="brand-table"></div></div></details>
<details id="sources"><summary>AI 引用了哪些网站？</summary><div class="disclosure-body source-detail"><div><h3>引用最多的五个网站</h3><div id="source-bars"></div><p class="fine">单位：引用次数，同一份回答可引用多个页面。</p></div><div><h3>官方网站和第三方文章</h3>{src_paras}</div></div></details>
<details id="more-evidence"><summary>{escape(scen_title)}</summary><div class="disclosure-body"><h3>{E(scen_heading)}</h3><div id="scenario-table" class="scroll-table"></div>{extra_html}</div></details>
{claims_html}
<details id="method"><summary>检测方法与指标口径</summary><div class="disclosure-body method">{"".join(f"<p>{R(m)}</p>" for m in method)}</div></details>
</div></section>'''

    if "sections" in appendix_settings:
        known = {"question-library", "platform-details", "rank", "sources", "more-evidence", "claims", "method"}
        selected = set(appendix_settings["sections"])
        if selected - known:
            raise ValueError(f"未知附录段落：{sorted(selected - known)}")
        for section_id in known - selected:
            # 这些固定顶层 details 不含嵌套 details；内容层文本已转义。
            appendix = re.sub(rf'<details id="{re.escape(section_id)}">.*?</details>', "", appendix, flags=re.S)

    data["config"] = {"focusBrand": focus, "allScope": ALL_SCOPE, "labels": labels, "platformsCn": Pc,
                      "completeAnswerReview": bool(review_html)}
    data["config"]["firstLabel"] = first_label
    data["categories_js"] = [{"name": x["name"]} for x in data["categories"]]
    payload = {k: data[k] for k in ("config", "brands", "scenarios", "questions", "sources", "claims", "matrix")}
    payload["categories"] = data["categories_js"]

    footer = c.get("footer") or f"{brand} · AI 可见度检测报告"
    body_class = ' class="reader-comparison"' if modern_view else ""
    secondary_link = ""
    if show_service and not (review_html or leaders_html):
        secondary_link = f'<a href="#service" class="quiet-on-dark">{E(hero.get("secondary_cta") or "查看定制方案")}</a>'
    css = CSS.read_text(encoding="utf-8") + theme_css
    if scoped_findings or fnd.get("conclusions") or fnd.get("evidence"):
        css += (HERE / "report_reader_findings.css").read_text(encoding="utf-8")
    provenance = escape(" ".join(theme_notes)).replace("--", "—")
    return f'''<!doctype html>
<!-- {provenance} -->
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{E(title)}</title><meta name="theme-color" content="{escape(tokens.get("navy", "#152641"))}">
<meta name="description" content="{E(description)}">
<style>{css}</style></head><body{body_class}>
<a class="skip" href="#findings">跳到监测发现</a>
<header class="mast"><div class="mast-inner"><a href="#cover" class="mast-logo" aria-label="{E(brand)}，回到报告首页">{mark}</a>
<nav aria-label="报告章节">{nav}</nav><a class="mast-doc" href="#appendix"><span aria-hidden="true">☰</span> {appendix_label}</a></div></header>
<main>
<section id="cover" class="hero{"" if art else " no-art"}">{art}<div class="hero-inner"><div class="hero-copy"><p class="hero-date">{E(hero.get("kicker") or f"{brand}品牌专属")} <i></i> 检测于 {date_dot}</p><h1>{"<br>".join(E(x) for x in lines)}</h1><p class="hero-deck">{deck_html}</p><div class="hero-links"><a class="light-btn" href="#findings">{E(hero.get("primary_cta") or "阅读监测发现")} <span aria-hidden="true">↓</span></a>{secondary_link}</div></div></div></section>
<div class="stat-wrap"><dl class="statline">{statline}</dl><p class="stat-note">{E(stat_note)}</p></div>
{findings}
{review_html}
{categories_html}
{service_html}
{delivery_html}
{appendix}</main><footer><div class="section-inner"><span>{E(footer)}</span><a href="#cover">回到报告首页 ↑</a></div></footer>
<noscript><p>开启 JavaScript 后可切换图表和搜索逐题数据。</p></noscript>
<script id="report-data" type="application/json">{_pack(payload)}</script>{att_data}<script>{JS.read_text(encoding="utf-8")}</script></body></html>
'''


# ── 命令行 ────────────────────────────────────────────────────────────────

def main(argv=None) -> int:
    """python3 -m geo.report_reader <results.json> --content <页面内容.json> --out <网页.html>"""
    import argparse
    import sys

    ap = argparse.ArgumentParser(prog="python3 -m geo.report_reader",
                                 description="results.json + 页面内容 → 品牌专属单文件阅读版网页")
    ap.add_argument("results", help="run.py 产出的 results.json")
    ap.add_argument("--content", required=True, help="页面内容 JSON（标志、官网配色、文案），见 examples/reader-brand.example/content.json")
    ap.add_argument("--out", required=True, help="输出 HTML；已存在时拒绝覆盖")
    args = ap.parse_args(argv)
    out = Path(args.out)
    if out.exists():
        print(f"输出已存在，不覆盖：{out}", file=sys.stderr)
        return 2
    content_path = Path(args.content)
    import hashlib
    results_bytes = Path(args.results).read_bytes()
    results = json.loads(results_bytes)
    content = json.loads(content_path.read_text(encoding="utf-8"))
    try:
        page = render(results, content, content_path.parent, results_sha256=hashlib.sha256(results_bytes).hexdigest())
    except ValueError as exc:
        print(f"页面内容不符合要求：{exc}", file=sys.stderr)
        return 2
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    print(f"已生成：{out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
