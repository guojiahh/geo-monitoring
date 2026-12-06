#!/usr/bin/env python3
"""W8 渲染：results.json（数据契约 v2）→ Markdown 报告全文。

结构铁律（范的必要项置顶，v2 杀手锏紧随，自由发挥垫底）：
  0 数据概况 → 1 核心GEO指标(加权) → 2 梯度漏斗 → 3 双模型对比 → 4 竞品对比
  → 5 信源分析 → 6 印象与建议 → 附录 证据链
三大指标一律取 metrics.weighted（分平台指标按 meta.platforms 权重合成），
加权口径与公式必须印出；分平台明细在「双模型对比」与加权值并排展示，不给客户黑箱数。
兼容过渡：metrics 若为 v1 平铺（{主体: 指标}）则直接当加权视图用，权重视为单平台直出。
零依赖 stdlib。任何输入字段缺失一律以 — / 0.0% / 空表兜底，绝不抛异常、绝不泄漏 "None"。
每个数字带 n= 与溯源说明（原始响应存档于 data/raw/<平台tag>/）。
"""

_KIND_LABEL = {"category": "品类推荐", "brand": "品牌直询"}

_TIER_ORDER = ("L1", "L2", "L3", "L4")
_TIER_LABEL = {"L1": "L1 泛需求", "L2": "L2 品类", "L3": "L3 场景约束", "L4": "L4 品牌直询"}
_TIER_DEF = {
    "L1": "只描述痛点，不点名品类——品牌自然流量的最上游",
    "L2": "中性品类词提问，零修饰——竞品同台的公平战场",
    "L3": "带真实用户场景约束——约束全部来自用户画像",
    "L4": "点名品牌问口碑/对比——存量心智的直接检验",
}

_METRIC_VIEWS = ("by_platform", "weighted", "by_tier", "natural")


# ---------- 兜底工具 ----------

def _d(v):
    """任意值 → dict（非 dict 一律空 dict）。"""
    return v if isinstance(v, dict) else {}


def _l(v):
    """任意值 → list（非 list 一律空 list）。"""
    return v if isinstance(v, list) else []


def _num(v):
    """真数字（排除 bool）→ float，其余 → None。"""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return None


def _s(v, default="—"):
    """安全字符串：None / 空白 → default，绝不产出 'None'。"""
    if v is None:
        return default
    t = str(v).strip()
    return t if t else default


def _pct(v, default="—"):
    n = _num(v)
    return default if n is None else "{:.1f}%".format(n * 100)


def _rank(v):
    n = _num(v)
    return "—" if n is None else "{:.1f}".format(n)


def _rec(v):
    n = _num(v)
    return "—" if n is None else "{:.2f}".format(n)


def _int(v, default=0):
    n = _num(v)
    return default if n is None else int(n)


def _cell(v, default="—"):
    """表格单元格：转义竖线与换行，防止 Markdown 表结构被撑破。"""
    return _s(v, default).replace("|", "／").replace("\n", " ")


# ---------- v2 共用工具（report_html 复用） ----------

def _platforms(meta):
    """meta.platforms → 清洗后的 [{tag,label,model,weight}]，缺字段兜底。"""
    out = []
    for p in _l(_d(meta).get("platforms")):
        pd = _d(p)
        out.append({
            "tag": _s(pd.get("tag"), ""),
            "label": _s(pd.get("label"), _s(pd.get("tag"))),
            "model": _s(pd.get("model")),
            "weight": _num(pd.get("weight")),
            "web_search": pd.get("web_search", True),
        })
    return out


def _wpct(w):
    """权重 0.6 → '60%'；无数 → '—'。"""
    n = _num(w)
    return "—" if n is None else "{:.0f}%".format(n * 100)


def _weighted_platforms(platforms):
    """参与加权的平台（剔除权重 0 的对照轨——如断网记忆层直测轨）。"""
    return [p for p in platforms if (_num(p.get("weight")) or 0) > 0]


def _weight_note(platforms):
    """加权口径正文：'豆包免费版60% + 豆包Pro40%'；对照轨（权重0）不入加权口径。"""
    parts = ["{}{}".format(p["label"], _wpct(p["weight"]))
             for p in _weighted_platforms(platforms)]
    return " + ".join(parts) if parts else "单平台直出（未配置多平台权重）"


def _weight_formula(platforms):
    """加权公式全文（附录用，必须印出，不给黑箱数）。"""
    wp = _weighted_platforms(platforms)
    if wp:
        expr = " + ".join("{}×{}".format(p["label"], _wpct(p["weight"])) for p in wp)
        extra = ("；权重 0 的对照轨（如断网记忆层直测）只出分平台明细，不进加权"
                 if len(wp) != len(platforms) else "")
        return ("加权公式：加权指标 = Σ(平台指标 × 平台权重) = {}；"
                "平均排名与推荐值仅在有数平台间按权重重归一化{}。".format(expr, extra))
    return "加权公式：加权指标 = Σ(平台指标 × 平台权重)；本轮未配置多平台，指标为单平台直出。"


def _view_weighted(metrics):
    """metrics → 加权视图。v2 取 metrics.weighted；v1 平铺则整体视为加权视图。"""
    m = _d(metrics)
    w = _d(m.get("weighted"))
    if w:
        return w
    return {k: v for k, v in m.items() if k not in _METRIC_VIEWS and isinstance(v, dict)}


def _view_natural(metrics):
    """自然口径视图（L1~L3，剔除点名题）：metrics.natural.weighted；缺失回退全口径加权。"""
    nat = _d(_d(metrics).get("natural"))
    w = _d(nat.get("weighted"))
    return w if w else _view_weighted(metrics)


def _has_natural(metrics):
    return bool(_d(_d(_d(metrics).get("natural"))).get("weighted"))


def _tiers_present(by_tier):
    """L1~L4 固定顺序 + 数据里出现的其他层（排序兜底）。"""
    extras = sorted(k for k in _d(by_tier) if k not in _TIER_ORDER)
    return list(_TIER_ORDER) + extras


FUNNEL_NOTE = ("方法论注记：①露出率 0.0% 表示该层全部样本中品牌一次未出现（0/n），"
               "按统计惯例其真实露出率的 95% 置信上界约为 3/n（如 n=70 时约 4%），"
               "结论应读作「不高于该上界」而非绝对为零；②L4 为点名提问，被提及近乎必然，"
               "其露出率不宜作为成绩解读，该层的信息量在推荐值与口碑内容。")


def _funnel_insight(brand, by_tier):
    """落差解读：找露出率最低的非 L4 层与 L4 的差值，生成销售叙事。纯文本，md/html 共用。"""
    by_tier = _d(by_tier)
    l4 = _num(_d(_d(by_tier.get("L4")).get(brand)).get("exposure_rate"))
    lows = []
    for tier in ("L1", "L2", "L3"):
        e = _num(_d(_d(by_tier.get(tier)).get(brand)).get("exposure_rate"))
        if e is not None:
            lows.append((tier, e))
    if l4 is None or not lows:
        return ("本轮分层样本不足（品牌直询层或非品牌层缺数据），暂无法量化各层落差，"
                "建议补齐四层样本后复测。")
    worst_tier, worst = min(lows, key=lambda t: t[1])
    worst_label = _TIER_LABEL.get(worst_tier, worst_tier)
    diff = (l4 - worst) * 100
    if diff > 0:
        return ("{l4}层露出率 {p4}，而 {lw}层仅 {pw}，落差 {d:.1f} 个百分点——用户点名品牌时 AI 答得上，"
                "但在用户还没想到品牌的自然入口（{lw}）中明显缺位。这段落差就是本轮量化出的 GEO 优化空间。").format(
            l4=_TIER_LABEL["L4"], p4=_pct(l4), lw=worst_label, pw=_pct(worst), d=diff)
    return ("非品牌层（{lw}，露出率 {pw}）不低于{l4}层（{p4}），品牌在自然入口已有占位，"
            "下一步优化重点应转向推荐排名与推荐语质量。").format(
        lw=worst_label, pw=_pct(worst), l4=_TIER_LABEL["L4"], p4=_pct(l4))


def _subject_sort_key(item):
    m = _d(item[1])
    exp = _num(m.get("exposure_rate"))
    rank = _num(m.get("avg_rank"))
    return (-(exp if exp is not None else -1.0), rank if rank is not None else float("inf"))


def _compete_conclusion(brand, weighted):
    """竞品矩阵结论一句话（加权口径）。md/html 共用。"""
    weighted = _d(weighted)
    subjects = [(str(k), _d(v)) for k, v in weighted.items()]
    if not subjects:
        return "本轮暂无可对比的主体数据。"
    ranked = sorted(subjects, key=_subject_sort_key)
    leader, lm = ranked[0]
    lead_exp = _num(_d(lm).get("exposure_rate")) or 0.0
    brand_exp = _num(_d(weighted.get(brand)).get("exposure_rate")) or 0.0
    if leader == brand:
        if len(ranked) > 1:
            second, sm = ranked[1]
            second_exp = _num(_d(sm).get("exposure_rate")) or 0.0
            return ("在 {} 个主体中，加权露出率第一名为目标品牌「{}」（{}），"
                    "领先第二名「{}」（{}）约 {:.1f} 个百分点。").format(
                len(ranked), brand, _pct(lead_exp), second, _pct(second_exp),
                (lead_exp - second_exp) * 100)
        return "本轮仅目标品牌「{}」一个主体（露出率 {}），暂无竞品可比。".format(brand, _pct(lead_exp))
    return "加权露出率第一名为「{}」（{}），目标品牌「{}」为 {}，落后约 {:.1f} 个百分点。".format(
        leader, _pct(lead_exp), brand, _pct(brand_exp), (lead_exp - brand_exp) * 100)


def _pr_conclusion(sources):
    """PR 杠杆结论一句话。md/html 共用。"""
    sources = _d(sources)
    clusters = [_d(c) for c in _l(sources.get("clusters"))]
    total = _int(sources.get("total_citations"))
    if not clusters:
        return ("本轮采集未捕获到可聚类的引用信源（共 {} 条），"
                "建议扩大问题样本后再评估 PR 投放优先级。").format(total)
    ordered = sorted(clusters, key=lambda c: -_int(c.get("count")))
    chain = " > ".join("{}（被引 {} 次）".format(_s(c.get("site")), _int(c.get("count")))
                       for c in ordered)
    return ("本轮共捕获引用 {} 条（n={} 个站点）。模型回答的信源集中度决定了内容投放的杠杆效率，"
            "建议 PR 资源按被引频次优先投放：{}。在高频信源站点布局品牌内容，"
            "对 AI 答案可见度的拉动最直接。").format(total, len(clusters), chain)


# ---------- 各节渲染 ----------

def _sec_overview(meta, questions, platforms, out):
    meta = _d(meta)
    brand = _s(meta.get("brand"), "目标品牌")
    aliases = [str(a) for a in _l(meta.get("aliases")) if _s(a, "")]
    industry = _s(meta.get("industry"))
    if platforms:
        plat_cell = "；".join("{}（{}，权重 {}）".format(p["label"], p["model"], _wpct(p["weight"]))
                              for p in platforms)
        plat_brief = "、".join(p["label"] for p in platforms)
    else:
        plat_cell = _s(meta.get("platform"))
        plat_brief = plat_cell
    start = _s(meta.get("collected_start"))
    end = _s(meta.get("collected_end"))
    n_q = _int(meta.get("n_questions"), len(_l(questions)))
    n_calls = _int(meta.get("n_calls"))

    out.append("## 0 数据概况")
    out.append("")
    out.append(
        "本报告针对品牌「{b}」（{ind}）在 {np} 个 AI 入口（{plat}）上的生成式引擎优化（GEO）表现进行摸底测试："
        "以真实用户视角构造 {nq} 个分层问题，共发起 {nc} 次真实接口调用，逐条记录模型回答后计算各项指标。".format(
            b=brand, ind=industry, np=max(len(platforms), 1), plat=plat_brief, nq=n_q, nc=n_calls))
    out.append("")
    out.append("| 项目 | 内容 |")
    out.append("|---|---|")
    out.append("| 目标品牌 | {} |".format(_cell(brand)))
    out.append("| 品牌别名 | {} |".format(_cell(" / ".join(aliases) if aliases else "—")))
    out.append("| 所属行业 | {} |".format(_cell(industry)))
    out.append("| 平台与模型 | {} |".format(_cell(plat_cell)))
    out.append("| 加权口径 | {} |".format(_cell(_weight_note(platforms))))
    out.append("| 采集时间窗 | {} ~ {} |".format(_cell(start), _cell(end)))
    out.append("| 问题数 | {} 个 |".format(n_q))
    out.append("| 题库版本 | {} |".format(_cell(meta.get("qbank_version"))))
    out.append("| 真实调用次数 | {} 次 |".format(n_calls))
    out.append("")
    out.append("> 所有数据来自真实接口调用，原始响应存档于 data/raw/（按平台 tag 分目录），可复核。本报告不含任何人工编造数据。")
    out.append("")


def _rank_note(questions, responses):
    """排名口径注记：排名只在被提及的回答上计算，若样本全部来自点名题（L4/brand），
    位次近乎恒为 1（问题主角必然先被说），必须明示，防止误读为自然推荐位次。"""
    tier_of = {}
    for q in _l(questions):
        qd = _d(q)
        if qd.get("id"):
            tier_of[qd["id"]] = _s(qd.get("tier"), "")
    natural = named = 0
    for r in _l(responses):
        rd = _d(r)
        if rd.get("mentioned"):
            if tier_of.get(_s(rd.get("question_id"), "")) == "L4":
                named += 1
            else:
                natural += 1
    if named and not natural:
        return ("口径注记：自然语境（L1–L3）中品牌从未进入任何推荐序列，故自然露出率为 0、"
                "无自然排名；点名题（L4）中被提及 {} 条、位次近乎恒为第一（问题主角必然先被说），"
                "该恒真位次已从头部指标剔除，仅保留在「2 梯度漏斗」与推荐值口径中。".format(named))
    if natural and named:
        return ("口径注记：头部露出率与排名仅计自然语境（L1–L3，{} 条被提及）；"
                "点名题（L4，{} 条被提及）位次恒真，不计入头部排名，仅用于推荐值与漏斗。".format(natural, named))
    return ""


def _tier_weight_note(metrics):
    """自然口径层权重公式（配置了 natural_tier_weights 才出现）。md/html 共用。"""
    tw = _d(_d(_d(metrics).get("natural")).get("tier_weights"))
    if not tw:
        return ""
    expr = " + ".join("{}×{:.0f}%".format(t, float(w) * 100) for t, w in sorted(tw.items()))
    return ("自然口径按层加权：{}（上游心智权重递减，层内先聚合再合成，"
            "缺数层权重重归一）。".format(expr))


def _sec_core_metrics(brand, natural_v, weighted, has_nat, platforms, questions, responses, scores, out, tw_note=""):
    nm = _d(_d(natural_v).get(brand))
    bm = _d(_d(weighted).get(brand))
    n_nat, n_all = _int(nm.get("n")), _int(bm.get("n"))
    cal = "自然口径 L1–L3，剔除点名题" if has_nat else "全口径"

    out.append("## 1 核心GEO指标")
    out.append("")
    out.append("以下为「{}」的三项核心指标（露出率/排名取{}；均基于真实调用逐条计算）：".format(brand, cal))
    out.append("")
    out.append("- **自然露出率 {}**（n={}）：用户在不点名品牌的自然提问下，模型回答提及「{}」的比例——品牌真实的 AI 可见度。".format(
        _pct(nm.get("exposure_rate"), default="0.0%"), n_nat, brand))
    nat_rank = _num(nm.get("avg_rank"))
    rank_txt = _rank(nm.get("avg_rank")) if nat_rank is not None else "—（从未进入推荐序列）"
    out.append("- **自然排名 {}**（n={}）：自然语境下被提及时在推荐序列中的平均位次，数值越小越靠前。点名题的恒真位次不计入。".format(
        rank_txt, n_nat))
    out.append("- **推荐值 {}**（n={}）：被提及（含点名题）时，模型按自建评分标准（0~1）对品牌推荐倾向的自评均值——衡量存量口碑。".format(
        _rec(bm.get("avg_recommend")), n_all))
    if has_nat:
        out.append("- 参考：全口径露出率（含点名题）为 {}（n={}），因点名题必然提及，仅作对照不作头条。".format(
            _pct(bm.get("exposure_rate"), default="0.0%"), n_all))
    out.append("")
    out.append("> **加权口径：{}**。三大指标由分平台指标按上述权重合成（公式见附录），分平台明细见「3 双模型对比」。{}".format(
        _weight_note(platforms), tw_note))
    out.append("")
    rn = _rank_note(questions, responses)
    if rn:
        out.append("> {}".format(rn))
        out.append("")

    # 逐问明细
    q_by_id = {}
    for q in _l(questions):
        qd = _d(q)
        qid = _s(qd.get("id"), "")
        if qid:
            q_by_id[qid] = qd
    score_by_rid = {}
    for sc in _l(scores):
        sd = _d(sc)
        rid = _s(sd.get("response_id"), "")
        if rid:
            score_by_rid[rid] = sd
    plat_label = {p["tag"]: p["label"] for p in platforms if p["tag"]}

    out.append("### 逐问明细")
    out.append("")
    out.append("| 问题 | 层 | 平台 | 是否提及 | 位次 | 推荐值 |")
    out.append("|---|---|---|---|---|---|")
    rows = 0
    for resp in _l(responses):
        rd = _d(resp)
        rid = _s(rd.get("id"), "")
        qd = q_by_id.get(_s(rd.get("question_id"), ""), {})
        q_text = _cell(qd.get("text"), _cell(rd.get("question_id")))
        tier = _s(_d(qd).get("tier"))
        tag = _s(rd.get("platform_tag"), "")
        plat = _cell(plat_label.get(tag, tag if tag else None))
        mentioned = bool(rd.get("mentioned"))
        pos_n = _num(rd.get("position"))
        pos = str(int(pos_n)) if (mentioned and pos_n is not None) else "—"
        rec = _rec(_d(score_by_rid.get(rid)).get("recommend_value")) if mentioned else "—"
        out.append("| {} | {} | {} | {} | {} | {} |".format(
            q_text, tier, plat, "是" if mentioned else "否", pos, rec))
        rows += 1
    if not rows:
        out.append("| — | — | — | — | — | — |")
    out.append("")
    out.append("> 逐问结果（n={}）均可对照附录证据链中的原始响应文件复核。".format(rows))
    out.append("")


def _sec_funnel(brand, metrics, out):
    by_tier = _d(_d(metrics).get("by_tier"))

    out.append("## 2 梯度漏斗")
    out.append("")
    out.append("四层问题梯度模拟用户从「只有痛点」到「点名品牌」的完整决策旅程，逐层考察「{}」的露出表现：".format(brand))
    out.append("")
    out.append("| 层 | 层定义 | 露出率 | 平均排名 | n |")
    out.append("|---|---|---|---|---|")
    for tier in _tiers_present(by_tier):
        tm = _d(_d(by_tier.get(tier)).get(brand))
        out.append("| {} | {} | {} | {} | {} |".format(
            _cell(_TIER_LABEL.get(tier, tier)),
            _cell(_TIER_DEF.get(tier, "—")),
            _pct(tm.get("exposure_rate")),
            _rank(tm.get("avg_rank")),
            _int(tm.get("n")) if tm else "—"))
    out.append("")
    out.append("**落差解读**：{}".format(_funnel_insight(brand, by_tier)))
    out.append("")
    out.append("> {}".format(FUNNEL_NOTE))
    out.append(">")
    out.append("> 分层指标由同一批真实调用按题目 tier 拆分（加权口径），n 见各行末列，可溯源至 data/raw/。")
    out.append("")

    # v2.2 意图切片：同一批自然语境问题按用户决策阶段（机械关键词规则）二次切分
    groups = _d(_d(metrics).get("by_intent_group"))
    if groups:
        out.append("### 意图切片（自然口径）")
        out.append("")
        out.append("把 L1–L3 的自然语境问题按用户决策阶段机械归组（规则见附录，非人工裁量），"
                   "考察「{}」在哪一类意图中缺席：".format(brand))
        out.append("")
        out.append("| 意图组 | {} 露出率 | 竞品最高 | n |".format(_cell(brand)))
        out.append("|---|---|---|---|")
        for gname, gview in groups.items():
            gv = _d(gview)
            bm = _d(gv.get(brand))
            best_name, best_exp = None, None
            for name, m in gv.items():
                if name == brand:
                    continue
                e = _num(_d(m).get("exposure_rate"))
                if e is not None and (best_exp is None or e > best_exp):
                    best_name, best_exp = name, e
            best = "{}（{}）".format(_cell(best_name), _pct(best_exp)) if best_name else "—"
            out.append("| {} | {} | {} | {} |".format(
                _cell(gname), _pct(bm.get("exposure_rate"), default="0.0%"),
                best, _int(bm.get("n"))))
        out.append("")
        out.append("> 意图组由题目 intent 字段按有序关键词表机械归组（首中即归，L4 点名题不参与），"
                   "规则全文见附录，保证切片可复盘。")
        out.append("")


def _sec_platforms(brand, metrics, weighted, platforms, out):
    by_platform = _d(_d(metrics).get("by_platform"))

    out.append("## 3 双模型对比")
    out.append("")
    out.append("同一批问题在各 AI 入口分别独立采集：免费版代表大众用户的真实入口，Pro 代表深度用户。分平台明细与加权合成并排给出：")
    out.append("")
    out.append("| 平台 | 模型 | 权重 | 露出率 | 平均排名 | 推荐值 | n |")
    out.append("|---|---|---|---|---|---|---|")
    rows = []
    listed = set()
    for p in platforms:
        listed.add(p["tag"])
        pm = _d(_d(by_platform.get(p["tag"])).get(brand))
        wp_txt = ("对照轨" if (_num(p["weight"]) or 0) == 0 and p.get("web_search") is False
                  else _wpct(p["weight"]))
        rows.append((p["label"], p["model"], wp_txt, pm))
    for tag in sorted(by_platform):
        if tag not in listed:
            pm = _d(_d(by_platform.get(tag)).get(brand))
            rows.append((_s(tag), "—", "—", pm))
    for label, model, wp, pm in rows:
        out.append("| {} | {} | {} | {} | {} | {} | {} |".format(
            _cell(label), _cell(model), wp, _pct(pm.get("exposure_rate")),
            _rank(pm.get("avg_rank")), _rec(pm.get("avg_recommend")), _int(pm.get("n"))))
    if not rows:
        out.append("| — | — | — | — | — | — | 0 |")
    bm = _d(_d(weighted).get(brand))
    ws = [p["weight"] for p in platforms if p["weight"] is not None]
    out.append("| **加权合成** | — | {} | {} | {} | {} | {} |".format(
        _wpct(sum(ws) if ws else None), _pct(bm.get("exposure_rate"), default="0.0%"),
        _rank(bm.get("avg_rank")), _rec(bm.get("avg_recommend")), _int(bm.get("n"))))
    out.append("")
    out.append("> 护栏：加权数只做展示层合成，底层永远保留分平台明细；权重与公式印在报告内（见附录），不提供黑箱数。")
    out.append("")


def _outcome_cell(dist, key):
    """结局分布单元格：'2 条（50.0%）'。"""
    d = _d(dist)
    n = _int(d.get("n"))
    c = _int(d.get(key))
    return "{} 条（{}）".format(c, _pct(c / n if n else None, default="—"))


def _sec_compete(brand, view, has_nat, metrics_all, out):
    view = _d(view)
    subjects = [(str(k), _d(v)) for k, v in view.items()]

    out.append("## 4 竞品对比")
    out.append("")
    cal = ("自然口径（L1–L3，剔除点名题）——竞品同台的公平战场，推荐值对每个被提及主体逐条评审，从未被提及则为 —"
           if has_nat else "加权口径（口径同「核心GEO指标」）")
    out.append("以下矩阵为各主体在同一批自然语境问题上的加权表现（{}）：".format(cal))
    out.append("")
    out.append("| 主体 | 露出率 | 平均排名 | 推荐值 | n |")
    out.append("|---|---|---|---|---|")
    for name, m in subjects:
        label = "**{}**".format(_cell(name)) if name == brand else _cell(name)
        out.append("| {} | {} | {} | {} | {} |".format(
            label, _pct(m.get("exposure_rate"), default="0.0%"),
            _rank(m.get("avg_rank")), _rec(m.get("avg_recommend")), _int(m.get("n"))))
    if not subjects:
        out.append("| — | — | — | — | 0 |")
    out.append("")
    out.append("**结论**：{}".format(_compete_conclusion(brand, view)))
    out.append("")
    out.append("> 矩阵各行基于同一批真实调用样本计算，n 见各行末列，明细可溯源至 data/raw/。")
    out.append("")

    # v2.2 四态结局分布：把连续指标折叠成一眼可读的离散结局
    outcomes = _d(_d(metrics_all).get("outcomes"))
    nat_dist = _d(outcomes.get("natural"))
    if nat_dist:
        thr = _num(outcomes.get("threshold"))
        thr_txt = _rec(thr) if thr is not None else "0.60"
        out.append("### 结局分布（自然口径）")
        out.append("")
        out.append("每条回答对每个主体归入且仅归入一态：未露出 / 提及·未推荐 / 提及·推荐 / 提及·未评"
                   "（评审值 ≥ {} 记为推荐；未评=提及但评审缺档）。".format(thr_txt))
        out.append("")
        out.append("| 主体 | 未露出 | 提及·未推荐 | 提及·推荐 | 提及·未评 |")
        out.append("|---|---|---|---|---|")
        for name, dist in nat_dist.items():
            label = "**{}**".format(_cell(name)) if name == brand else _cell(name)
            out.append("| {} | {} | {} | {} | {} |".format(
                label, _outcome_cell(dist, "未露出"), _outcome_cell(dist, "提及·未推荐"),
                _outcome_cell(dist, "提及·推荐"), _outcome_cell(dist, "提及·未评")))
        out.append("")
        l4b = _d(_d(outcomes.get("l4")).get(brand))
        if l4b:
            out.append("> 点名语境（L4）下「{}」共 {} 条：提及·推荐 {} 条 / 提及·未推荐 {} 条 / "
                       "提及·未评 {} 条 / 未露出 {} 条——存量口碑的离散读法，与上表自然口径分开呈现。".format(
                           brand, _int(l4b.get("n")), _int(l4b.get("提及·推荐")),
                           _int(l4b.get("提及·未推荐")), _int(l4b.get("提及·未评")),
                           _int(l4b.get("未露出"))))
            out.append("")


def _sec_sources(sources, search_behavior, platforms, out):
    sources = _d(sources)
    clusters = [_d(c) for c in _l(sources.get("clusters"))]

    out.append("## 5 信源分析")
    out.append("")
    out.append("| 站点 | 域名 | 被引次数 | 示例链接 |")
    out.append("|---|---|---|---|")
    for c in clusters:
        samples = [str(u) for u in _l(c.get("sample_urls")) if _s(u, "")]
        out.append("| {} | {} | {} | {} |".format(
            _cell(c.get("site")), _cell(c.get("domain")), _int(c.get("count")),
            _cell(samples[0] if samples else "—")))
    if not clusters:
        out.append("| — | — | 0 | — |")
    out.append("")
    out.append("**PR 杠杆结论**：{}".format(_pr_conclusion(sources)))
    out.append("")
    out.append("> 信源统计来自各次回答附带的真实引用链接，原始记录存档于 data/raw/。")
    out.append("")

    # v2.2 检索行为：信源的上游——模型实际敲进搜索框的检索词
    sb = _d(search_behavior)
    if sb.get("by_platform"):
        plat_label = {p["tag"]: p["label"] for p in (platforms or []) if p.get("tag")}
        out.append("### 检索行为（模型搜了什么）")
        out.append("")
        out.append("信源回答「模型在读谁」，检索词回答更上游的问题——「模型替用户搜了什么」。"
                   "以下检索词全部取自各次调用落盘的 web_search 调用记录，一字未改：")
        out.append("")
        out.append("| 平台 | 联网触发 | 触发率 | 检索调用 | 检索词条数 |")
        out.append("|---|---|---|---|---|")
        for tag, st in _d(sb.get("by_platform")).items():
            sd = _d(st)
            out.append("| {} | {}/{} | {} | {} 次 | {} 条 |".format(
                _cell(plat_label.get(tag, tag)), _int(sd.get("n_with_search")),
                _int(sd.get("n_records")), _pct(sd.get("trigger_rate")),
                _int(sd.get("n_calls")), _int(sd.get("n_queries"))))
        out.append("")
        out.append("> 未触发联网的回答为纯模型记忆作答——该比例越高，"
                   "品牌越依赖训练语料中的既有印象而非实时内容。")
        out.append("")

        biq = _d(sb.get("brand_in_queries"))
        hits = [(name, _d(v)) for name, v in biq.items()
                if _int(_d(v).get("natural")) or _int(_d(v).get("l4"))]
        out.append("**检索词层品牌心智**（自然语境下模型主动把谁写进检索词——比回答提及更上游的信号）：")
        out.append("")
        if hits:
            out.append("| 品牌 | 自然语境命中 | 点名语境命中 |")
            out.append("|---|---|---|")
            for name, v in sorted(hits, key=lambda kv: -_int(kv[1].get("natural"))):
                out.append("| {} | {} 条 | {} 条 |".format(
                    _cell(name), _int(v.get("natural")), _int(v.get("l4"))))
        else:
            out.append("- 本轮全部检索词均未出现任何在测品牌名（模型以品类词检索）。")
        out.append("")
        terms = [_d(t) for t in _l(sb.get("top_terms"))][:12]
        if terms:
            out.append("**高频检索词段**（品牌需要赢下的真实搜索面）：{}".format(
                "、".join("{}（{}次）".format(_cell(t.get("term")), _int(t.get("count")))
                          for t in terms)))
            out.append("")
        samples = [_d(s) for s in _l(sb.get("natural_brand_query_samples"))][:5]
        if samples:
            out.append("自然语境含品牌检索词示例：")
            for s in samples:
                out.append("- {}（{}，{}，命中「{}」）".format(
                    _cell(s.get("query")), _cell(s.get("question_id")),
                    _cell(plat_label.get(s.get("platform_tag"), s.get("platform_tag"))),
                    _cell(s.get("brand"))))
            out.append("")


def _sec_impressions(impressions, extras, out):
    impressions = _d(impressions)

    out.append("## 6 印象与建议")
    out.append("")
    out.append("### 正面印象")
    out.append("")
    pos = [_d(x) for x in _l(impressions.get("positive"))]
    if pos:
        for item in pos:
            out.append("- {}（证据：{}）".format(_cell(item.get("title")), _s(item.get("evidence_response_id"))))
    else:
        out.append("- 本轮未捕获正面印象标签。")
    out.append("")
    out.append("### 负面印象")
    out.append("")
    neg = [_d(x) for x in _l(impressions.get("negative"))]
    if neg:
        for item in neg:
            out.append("- {}（证据：{}）".format(_cell(item.get("title")), _s(item.get("evidence_response_id"))))
    else:
        out.append("- 本轮未捕获负面印象标签。")
    out.append("")
    out.append("> 每条印象标签均挂接具体回答（response_id），可在附录证据链中定位原始响应文件核对。")
    out.append("")
    out.append("### 附加观察")
    out.append("")
    out.append(extras if isinstance(extras, str) and extras.strip() else "—")
    out.append("")


def _sec_appendix(questions, rubric, responses, platforms, meta, out):
    out.append("## 附录 证据链")
    out.append("")

    qv = _s(_d(meta).get("qbank_version"), "")
    if qv:
        out.append("> 题库版本（内容哈希）：`{}`——复测须使用同版本题库方可与本轮直接对比。".format(qv))
        out.append("")

    out.append("### 问题全列表")
    out.append("")
    out.append("| 编号 | 层 | 问题 | 类型 | 用户画像 | 意图 |")
    out.append("|---|---|---|---|---|---|")
    qs = [_d(q) for q in _l(questions)]
    for q in qs:
        kind = _KIND_LABEL.get(q.get("kind"), _s(q.get("kind")))
        tier = _TIER_LABEL.get(q.get("tier"), _s(q.get("tier")))
        out.append("| {} | {} | {} | {} | {} | {} |".format(
            _cell(q.get("id")), _cell(tier), _cell(q.get("text")), kind,
            _cell(q.get("persona")), _cell(q.get("intent"))))
    if not qs:
        out.append("| — | — | — | — | — | — |")
    out.append("")

    rubric = _d(rubric)
    out.append("### 推荐值评分标准（rubric）")
    out.append("")
    out.append("| 分值 | 判据 |")
    out.append("|---|---|")
    levels = [_d(x) for x in _l(rubric.get("levels"))]
    for lv in levels:
        out.append("| {} | {} |".format(_rec(lv.get("score")), _cell(lv.get("label"))))
    if not levels:
        out.append("| — | — |")
    out.append("")
    out.append("> 评分标准由模型「{}」自建后用于逐条自评（量表 {}），rubric 原始记录：{}。".format(
        _s(rubric.get("generated_by")), _s(rubric.get("scale")), _s(rubric.get("rubric_raw_file"))))
    out.append("")

    out.append("### 平台清单与加权公式")
    out.append("")
    out.append("| tag | 平台 | 模型 | 权重 |")
    out.append("|---|---|---|---|")
    for p in platforms:
        out.append("| {} | {} | {} | {} |".format(
            _cell(p["tag"] if p["tag"] else None), _cell(p["label"]),
            _cell(p["model"]), _wpct(p["weight"])))
    if not platforms:
        out.append("| — | — | — | — |")
    out.append("")
    out.append(_weight_formula(platforms))
    out.append("")
    out.append("> 加权只做展示层合成，分平台明细永久保留于 metrics.by_platform，任何一列都可独立复算。")
    out.append("")

    rules = [_d(r) for r in _l(_d(meta).get("intent_group_rules"))]
    if rules:
        out.append("### 意图分组规则")
        out.append("")
        out.append("| 意图组 | 关键词（有序，首中即归组） |")
        out.append("|---|---|")
        for r in rules:
            kws = "、".join(str(k) for k in _l(r.get("keywords"))) or "（兜底组：未命中前列关键词的全部意图）"
            out.append("| {} | {} |".format(_cell(r.get("group")), _cell(kws)))
        out.append("")
        out.append("> 分组为机械子串匹配（对题目 intent 字段），无人工与 LLM 裁量；L4 点名题不参与意图切片。")
        out.append("")

    out.append("### 原始响应文件")
    out.append("")
    files = 0
    for resp in _l(responses):
        rd = _d(resp)
        out.append("- {} → {}".format(_s(rd.get("id")), _s(rd.get("raw_file"))))
        files += 1
    if not files:
        out.append("- 本轮无原始响应文件记录。")
    out.append("")
    out.append("> 上述文件均为采集时原样落盘的模型响应（data/raw/<平台tag>/ 目录），不可变、可回放，供逐项复核。")
    out.append("")


# ---------- 入口 ----------

def render(results):
    """results dict（契约见 fixtures/results.sample.json，v2）→ Markdown 报告全文。签名不变。"""
    r = _d(results)
    meta = _d(r.get("meta"))
    brand = _s(meta.get("brand"), "目标品牌")
    platforms = _platforms(meta)
    metrics = _d(r.get("metrics"))
    weighted = _view_weighted(metrics)
    end = _s(meta.get("collected_end"), "")
    report_date = end.split("T")[0] if end else "—"

    out = []
    out.append("# 「{}」GEO 摸底测试报告".format(brand))
    out.append("")
    out.append("报告日期：{} ｜ 生成工具：{}".format(report_date, _s(meta.get("generator"), "geo-scope")))
    out.append("")

    _sec_overview(meta, r.get("questions"), platforms, out)
    natural_v = _view_natural(metrics)
    has_nat = _has_natural(metrics)
    _sec_core_metrics(brand, natural_v, weighted, has_nat, platforms, r.get("questions"), r.get("responses"), r.get("scores"), out,
                      tw_note=_tier_weight_note(metrics))
    _sec_funnel(brand, metrics, out)
    _sec_platforms(brand, metrics, weighted, platforms, out)
    _sec_compete(brand, natural_v, has_nat, metrics, out)
    _sec_sources(r.get("sources"), r.get("search_behavior"), platforms, out)
    _sec_impressions(r.get("impressions"), r.get("extras_freeform"), out)
    _sec_appendix(r.get("questions"), r.get("rubric"), r.get("responses"), platforms, meta, out)

    return "\n".join(out)
