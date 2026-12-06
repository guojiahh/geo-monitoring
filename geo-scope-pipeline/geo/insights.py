#!/usr/bin/env python3
"""派生层 v2.3：results.json → 拆解报告所需的叙事事实与判词。

原则：
- 纯函数、零网络、纯离线可复算；
- 每个产出带 basis（计算口径一句话）——判词与依据成对出现，
  无 mock 原则延伸到定性层：不许出现无依据的定性词；
- 目标值一律取组内霸主实测值（可达性有实证），不拍脑袋；
- 字段缺失一律优雅降级（返回 None 或空结构），渲染层负责隐藏对应小节。
"""

import re
from collections import Counter


from . import intents
from .metrics import RECOMMEND_THRESHOLD
from .report import _d, _int, _l, _num, _s, _view_natural, _view_weighted
from .sources import domain_of


# ---------- 基础视图 ----------

def _brand(results):
    return _s(_d(_d(results).get("meta")).get("brand"), "目标品牌")


def _nat_subjects(results):
    """自然口径加权视图 {subject: metrics}；无自然口径回退全口径加权。"""
    return _d(_view_natural(_d(results).get("metrics")))


def _tier_by_qid(results):
    out = {}
    for q in _l(_d(results).get("questions")):
        qd = _d(q)
        if qd.get("id"):
            out[qd["id"]] = _s(qd.get("tier"), "")
    return out


# ---------- 01 现状 ----------

def industry_stats(results):
    """行业语境：均值/品牌位次/第一名差距（自然口径全主体）。"""
    view = _nat_subjects(results)
    brand = _brand(results)
    rows = [(name, _num(_d(m).get("exposure_rate")) or 0.0) for name, m in view.items()]
    if not rows:
        return None
    rows.sort(key=lambda t: -t[1])
    avg = round(sum(v for _, v in rows) / len(rows), 6)
    rank = next((i + 1 for i, (n, _) in enumerate(rows) if n == brand), None)
    leader, leader_exp = rows[0]
    brand_exp = next((v for n, v in rows if n == brand), 0.0)
    runner = rows[1] if len(rows) > 1 else (None, None)
    return {
        "avg_exposure": round(avg, 4), "n_subjects": len(rows),
        "brand_rank": rank, "brand_exposure": brand_exp,
        "leader": leader, "leader_exposure": leader_exp,
        "gap": round(leader_exp - brand_exp, 4),
        # 品牌自己是第一名时，叙事参照系换成第二名（挑战者），杜绝"自己对比自己"
        "runner_up": runner[0], "runner_up_exposure": runner[1],
        "basis": "自然口径（L1–L3）加权露出率；行业均值为全体 {} 个在测主体（含目标品牌）的算术平均".format(len(rows)),
    }


def platform_leaders(results):
    """每平台自然口径第一名及品牌自身值（并列必须披露）。无 natural.by_platform 时返回 []。"""
    nat = _d(_d(_d(results).get("metrics")).get("natural"))
    bp = _d(nat.get("by_platform"))
    brand = _brand(results)
    out = []
    for tag, subj in bp.items():
        rows = [(name, _num(_d(m).get("exposure_rate")) or 0.0)
                for name, m in _d(subj).items()]
        if not rows:
            continue
        rows.sort(key=lambda t: -t[1])
        top = rows[0][1]
        tied = [n for n, v in rows if v == top and n != brand] or [rows[0][0]]
        be = next((v for n, v in rows if n == brand), 0.0)
        out.append({"tag": tag, "leader": "、".join(tied), "leader_exposure": top,
                    "brand_exposure": be, "tied": len(tied)})
    return out


# ---------- 02 病因 ----------

def causal_chain(results):
    """搜谁→读谁→说谁 三环节因果链与断点。缺 search_behavior 返回 None。"""
    r = _d(results)
    sb = _d(r.get("search_behavior"))
    if not _d(sb.get("by_platform")):
        return None
    brand = _brand(r)
    biq = _d(sb.get("brand_in_queries"))
    b_nat = _int(_d(biq.get(brand)).get("natural"))
    comp_nat = sum(_int(_d(v).get("natural")) for k, v in biq.items() if k != brand)
    clusters = [_d(c) for c in _l(_d(r.get("sources")).get("clusters"))]
    top_domains = [{"site": _s(c.get("site"), _s(c.get("domain"))),
                    "count": _int(c.get("count"))} for c in clusters[:3]]
    ist = industry_stats(r) or {}
    say_brand = _num(ist.get("brand_exposure")) or 0.0
    say_leader = ist.get("leader")
    say_leader_exp = _num(ist.get("leader_exposure")) or 0.0
    # 读环节的"你"：引用头部信源的自然回答中品牌同场出现次数（矩阵行求和）
    _matrix = domain_competitor_matrix(r)
    brand_cooccur = sum(_int(_d(_d(row).get("per_brand")).get(_brand(r))) for row in _matrix)
    n_top_domains = len(_matrix)

    if b_nat == 0 and comp_nat > 0:
        break_point = "搜"
        verdict = ("链条断在最上游：自然语境下模型主动把竞品写进检索词 {} 条，"
                   "「{}」0 条——模型压根不会替用户去搜你，后两环无从谈起。"
                   .format(comp_nat, brand))
    elif say_brand == 0.0:
        break_point = "说"
        verdict = "检索层有存在感，但回答层露出为 0——内容被搜到却未被采信，问题在信源质量。"
    else:
        break_point = None
        verdict = "三环节均有存在感，优化重点转向位次与推荐语质量。"
    # 回答层的对比对象：品牌自己是第一名时换成第二名，防止"自己 vs 自己"
    vs_name, vs_exp = say_leader, say_leader_exp
    if say_leader == _brand(r):
        vs_name = ist.get("runner_up")
        vs_exp = _num(ist.get("runner_up_exposure")) or 0.0
    return {
        "search": {"brand_natural": b_nat, "competitors_natural": comp_nat},
        "read": {"total_citations": _int(_d(r.get("sources")).get("total_citations")),
                 "top_domains": top_domains, "brand_cooccur": brand_cooccur,
                 "n_top_domains": n_top_domains},
        "say": {"brand_exposure": say_brand, "leader": say_leader,
                "leader_exposure": say_leader_exp,
                "vs_name": vs_name, "vs_exposure": vs_exp,
                "brand_is_leader": say_leader == _brand(r)},
        "break_point": break_point, "verdict": verdict,
        "basis": ("搜=模型实际发出的搜索词中是否出现品牌名（搜索请求原文逐条可查）；"
                  "读=引用信源计数及引用回答中的品牌同场出现；说=自然口径露出率"),
    }


def entity_diagnosis(results, confusion_terms=None):
    """品牌实体强度：L4 被提及回答中需「旗下」锚定的占比 + 可选混淆词计数。"""
    r = _d(results)
    tier_of = _tier_by_qid(r)
    l4 = [_d(x) for x in _l(r.get("responses"))
          if tier_of.get(_s(_d(x).get("question_id"), "")) == "L4" and _d(x).get("mentioned")]
    if not l4:
        return None
    anchored = sum(1 for x in l4 if "旗下" in _s(x.get("answer_text"), ""))
    confusion = {}
    for term in confusion_terms or []:
        t = str(term).strip()
        if t:
            confusion[t] = sum(1 for x in l4 if t in _s(x.get("answer_text"), ""))
    share = anchored / len(l4)
    if share >= 0.5:
        verdict = "弱实体：过半点名回答需模型用「××旗下」来解释品牌是什么——品牌在模型知识中无独立地位"
    elif share >= 0.2:
        verdict = "实体偏弱：相当比例回答需要归属锚定"
    else:
        verdict = "实体基本独立：点名回答极少需要归属解释"
    return {"l4_mentioned": len(l4), "anchored": anchored,
            "anchored_share": round(share, 4), "confusion": confusion,
            "verdict": verdict,
            "basis": "{} 条点名回答逐条机读，{} 条需「××旗下」解释品牌是谁（逐条可查，见数据报告）".format(
                len(l4), anchored)}


def freshness(results):
    """检索词新鲜度偏好：含 4 位年份词的检索词条数。缺检索数据返回 None。"""
    sb = _d(_d(results).get("search_behavior"))
    terms = [_d(t) for t in _l(sb.get("top_terms"))]
    if not _d(sb.get("by_platform")):
        return None
    total_q = sum(_int(_d(v).get("n_queries")) for v in _d(sb.get("by_platform")).values())
    year_terms = [t for t in terms
                  if _s(t.get("term"), "").rstrip("年").isdigit()
                  and len(_s(t.get("term"), "").rstrip("年")) == 4]
    year_hits = sum(_int(t.get("count")) for t in year_terms)
    if not year_hits:
        return None
    return {"year_hits": year_hits, "total_queries": total_q,
            "terms": [{"term": _s(t.get("term")), "count": _int(t.get("count"))}
                      for t in year_terms],
            "verdict": "模型检索强偏好新鲜内容：稿件须显式标注年份并持续更新，陈年内容在检索环节即被过滤",
            "basis": "高频检索词段中 4 位年份词的出现次数合计"}


# ---------- 03 处方 ----------

_GROUP_ACTIONS = {
    "口碑与信任验证": ("采购FAQ / 口碑证言", "围绕真实监测问题组织可直接引用的问答与第三方证言，覆盖退费/保障/真实性质疑"),
    "价格与预算决策": ("价格对比页", "结构化费用说明与同价位横向对比表——模型偏好可直接引用的价格表格"),
    "对比与盘点": ("品牌选型指南", "承接候选名单与品牌比较问题的对比表内容，把自己写进「主流选项」叙事"),
    "选购与适配筛选": ("场景解决方案", "按年龄/基础/场景的适配指南，用业务场景与能力边界建立品牌关联"),
    "需求与方法探索": ("方法论科普", "痛点求助与方法咨询的品类词内容占位——不推销，先出现在答案里"),
}


def domain_competitor_matrix(results, top_n=8):
    """信源域名 × 竞品共现（**自然口径**）：该域名被引用的 L1–L3 回答里
    brand_order 含该主体的回答数——「在哪个信源上打谁」的依据。

    口径修正（对抗验证发现）：L4 点名题的引用会把目标品牌自己的共现数灌高
    （某些站点的品牌共现几乎全部来自点名题），与"自然战场"语义相悖，
    故一律剔除 L4 回答后再计数。"""
    r = _d(results)
    clusters = [_d(c) for c in _l(_d(r.get("sources")).get("clusters"))][:top_n]
    if not clusters:
        return []
    tier_of = _tier_by_qid(r)
    top = {_s(c.get("domain"), ""): _s(c.get("site"), _s(c.get("domain"))) for c in clusters}
    counts = {d: {} for d in top}
    for resp in _l(r.get("responses")):
        rd = _d(resp)
        tier = tier_of.get(_s(rd.get("question_id"), ""), "")
        if tier == "L4":
            continue
        doms = {domain_of(_s(_d(c).get("url"), "")) for c in _l(rd.get("citations"))}
        for d in doms & set(top):
            for name in _l(rd.get("brand_order")):
                counts[d][str(name)] = counts[d].get(str(name), 0) + 1
    out = []
    for c in clusters:
        d = _s(c.get("domain"), "")
        out.append({"domain": d, "site": top.get(d, d), "citations": _int(c.get("count")),
                    "per_brand": counts.get(d, {}),
                    "basis": "自然口径（L1–L3）回答级共现，L4 点名题引用已剔除"})
    return out


def optimization_units(results):
    """优化单元：品牌落后于组内霸主的意图组 → 行动行。目标=霸主实测值。"""
    r = _d(results)
    groups = _d(_d(r.get("metrics")).get("by_intent_group"))
    if not groups:
        return []
    brand = _brand(r)
    # 组内代表问题：该组问题里霸主被提及的题（按霸主位次靠前优先）
    q_group, q_text, q_persona = {}, {}, {}
    for q in _l(r.get("questions")):
        qd = _d(q)
        if not qd.get("id") or _s(qd.get("tier"), "") == "L4":
            continue
        q_group[qd["id"]] = intents.group_of(qd)
        q_text[qd["id"]] = _s(qd.get("text"))
        q_persona[qd["id"]] = _s(qd.get("persona"), "")
    resp_by_qid = {}
    for x in _l(r.get("responses")):
        xd = _d(x)
        resp_by_qid.setdefault(_s(xd.get("question_id"), ""), []).append(xd)

    matrix = domain_competitor_matrix(r)
    units = []
    for gname, gview in groups.items():
        gv = _d(gview)
        bm = _d(gv.get(brand))
        b_exp = _num(bm.get("exposure_rate")) or 0.0
        leader, l_exp = None, 0.0
        for name, m in gv.items():
            if name == brand:
                continue
            e = _num(_d(m).get("exposure_rate"))
            if e is not None and e > l_exp:
                leader, l_exp = name, e
        if not leader or l_exp <= b_exp:
            # 品牌已是该阵地第一 → 维持型单元（领先阵地明说"维持即可"，资源让位于洼地）
            if leader is not None and b_exp > 0:
                units.append({
                    "group": gname, "priority": "维持", "hold": True, "persona": "",
                    "current": b_exp, "target": b_exp, "leader": leader,
                    "tied": 1, "n": _int(bm.get("n")), "examples": [],
                    "content_format": _GROUP_ACTIONS.get(gname, ("品类内容", ""))[0],
                    "action": "该阵地已领先（第二名「{}」{:.1f}%）：保持内容更新频率与年份新鲜度即可，"
                              "增量资源转向落后阵地".format(leader, l_exp * 100),
                    "source_hint": None,
                    "basis": "品牌露出 {:.1f}% ≥ 最强竞品 {:.1f}%".format(b_exp * 100, l_exp * 100),
                })
            continue
        tied = [n for n, m in gv.items()
                if n != brand and _num(_d(m).get("exposure_rate")) == l_exp]
        # 优先级看差距，不只看霸主水位——82%→84% 的 2pp 噪声差不配"高优"
        gap = l_exp - b_exp
        if gap >= 0.15 and l_exp >= 0.30:
            priority = "高"
        elif gap >= 0.05:
            priority = "中"
        else:
            priority = "低"
        examples = []
        for qid, g in q_group.items():
            if g != gname:
                continue
            best_pos = None
            for x in resp_by_qid.get(qid, []):
                order = [str(b) for b in _l(x.get("brand_order"))]
                if leader in order:
                    pos = order.index(leader) + 1
                    best_pos = pos if best_pos is None else min(best_pos, pos)
            if best_pos is not None:
                examples.append((best_pos, qid))
        examples.sort()
        ex_out = [{"question_id": qid, "text": q_text.get(qid, qid), "leader_position": pos}
                  for pos, qid in examples[:3]]
        # 信源建议：该霸主共现最多的域名
        best_dom = None
        best_hits = 0
        for row in matrix:
            hits = _int(_d(row.get("per_brand")).get(leader))
            if hits > best_hits:
                best_dom, best_hits = row, hits
        fmt, action = _GROUP_ACTIONS.get(gname, ("品类内容", "围绕该组真实问题产出可引用内容"))
        pcount = {}
        for qid, g in q_group.items():
            if g == gname and q_persona.get(qid, "").strip("—"):
                pcount[q_persona[qid]] = pcount.get(q_persona[qid], 0) + 1
        top_persona = max(pcount, key=pcount.get) if pcount else ""
        units.append({
            "group": gname, "priority": priority, "persona": top_persona,
            "current": b_exp, "target": l_exp, "leader": leader,
            "tied": len(tied), "n": _int(bm.get("n")),
            "examples": ex_out, "content_format": fmt, "action": action,
            "source_hint": ({"site": _s(best_dom.get("site")), "domain": _s(best_dom.get("domain")),
                             "leader_hits": best_hits} if best_dom else None),
            "basis": ("目标=组内霸主「{}」实测露出（可达性有实证）；优先级按差距分档"
                      "（差距≥15pp 且霸主≥30% 高 / 差距≥5pp 中 / 其余低；品牌已领先的阵地列为维持）"
                      ).format(leader),
        })
    _prio = {"高": 0, "中": 1, "低": 2, "维持": 3}
    units.sort(key=lambda u: (_prio.get(u["priority"], 9),
                              -(u["target"] - u["current"]), -u["target"]))
    return units


# ---------- 04 难度与路线 ----------

_REG_RULES = (
    (("医疗", "健康", "药", "诊所"), 5, "医疗健康属 YMYL 高敏话题，AI 安全过滤严格，需权威背书"),
    (("金融", "保险", "投资", "理财"), 5, "金融投资属 YMYL 高敏话题，AI 回答保守，需强资质信源"),
    (("教育", "英语", "K12", "学科", "培训", "启蒙"), 3,
     "教培行业政策敏感（双减语境），模型措辞审慎，第三方口碑与合规表述权重高"),
    (("电商", "零售", "消费"), 2, "常规消费品类，无特殊内容监管"),
)


def difficulty(results, confusion_terms=None):
    """三维优化难度（1~5，越高越难）：实体基础 / 语料拥挤度 / 行业合规敏感度。
    公式明示：总难度 = 可评估维度均值。每维带判词+依据。"""
    r = _d(results)
    dims = []

    ist = industry_stats(r) or {}
    e = _num(ist.get("brand_exposure")) or 0.0
    sb = _d(r.get("search_behavior"))
    biq = _d(sb.get("brand_in_queries"))
    s_hits = _int(_d(biq.get(_brand(r))).get("natural")) if biq else None
    ent = entity_diagnosis(r, confusion_terms) or {}
    if e == 0.0 and (s_hits == 0 or (s_hits is None and _num(ent.get("anchored_share")) is not None)):
        score1, v1 = 5, "弱实体"
    elif e < 0.05:
        score1, v1 = 4, "实体偏弱"
    elif e < 0.15:
        score1, v1 = 3, "实体中等"
    elif e < 0.30:
        score1, v1 = 2, "实体较强"
    else:
        score1, v1 = 1, "实体稳固"
    b1 = "自然露出 {:.1f}%".format(e * 100)
    if s_hits is not None:
        b1 += "；检索词自然命中 {} 条".format(s_hits)
    if _num(ent.get("anchored_share")) is not None:
        b1 += "；{:.0f}%（{}/{} 条）点名回答需用「××旗下」解释品牌是谁（见病因拆解·实体诊断）".format(
            (ent.get("anchored_share") or 0) * 100, _int(ent.get("anchored")),
            _int(ent.get("l4_mentioned")))
    dims.append({"dimension": "品牌实体基础", "score": score1, "verdict": v1, "reason": b1})

    view = _nat_subjects(r)
    brand = _brand(r)
    comp_exps = sorted((_num(_d(m).get("exposure_rate")) or 0.0
                        for n, m in view.items() if n != brand), reverse=True)
    if comp_exps:
        strong = sum(1 for v in comp_exps if v >= 0.10)
        top = comp_exps[0]
        if strong >= 4 or top >= 0.50:
            score2, v2 = 4, "红海拥挤"
        elif strong >= 2:
            score2, v2 = 3, "中度拥挤"
        elif strong == 1:
            score2, v2 = 2, "弱竞争"
        else:
            score2, v2 = 1, "蓝海空位"
        dims.append({"dimension": "语料库拥挤度", "score": score2, "verdict": v2,
                     "reason": "{} 个竞品自然露出 ≥10%，最高 {:.1f}%——对手已占位的答案份额需要挤占".format(
                         strong, top * 100)})

    industry = _s(_d(r.get("meta")).get("industry"), "")
    reg = None
    for keys, score, reason in _REG_RULES:
        if any(k in industry for k in keys):
            reg = {"dimension": "行业合规敏感度", "score": score,
                   "verdict": {5: "高敏感", 3: "中敏感", 2: "低敏感"}.get(score, "中敏感"),
                   "reason": reason + "。判分：行业词「{}」命中明示规则表，记 {}/5（规则表全文见文末方法论声明）".format(
                       industry, score)}
            break
    if reg:
        dims.append(reg)
    elif industry:
        dims.append({"dimension": "行业合规敏感度", "score": None, "verdict": "未评估",
                     "reason": "行业「{}」未命中规则表，不做无依据判词".format(industry)})

    scored = [d["score"] for d in dims if isinstance(d.get("score"), int)]
    total = round(sum(scored) / len(scored), 1) if scored else None
    overall = None
    if total is not None:
        overall = "高" if total > 3.5 else ("中" if total >= 2.5 else "低")
    arith = ("({})/{} = {}".format("+".join(str(s) for s in scored), len(scored), total)
             if scored else "")
    return {"dimensions": dims, "total": total, "overall": overall,
            "formula": "总难度 = 可评估维度得分均值（1~5，越高越难）",
            "arithmetic": arith,
            "basis": "全部得分由实测数字与明示规则表推导，无人工裁量"}


def roadmap(results, confusion_terms=None):
    """30/60/90 天路线：实体夯实 → 信源布点 → 复测差分。规则生成，动作全部挂数据依据。"""
    r = _d(results)
    ent = entity_diagnosis(r, confusion_terms)
    units = optimization_units(r)
    matrix = domain_competitor_matrix(r, top_n=3)
    fresh = freshness(r)
    qv = _s(_d(r.get("meta")).get("qbank_version"), "")
    brand = _brand(r)

    ent_weak = bool(ent) and (_num(_d(ent).get("anchored_share")) or 0) >= 0.2
    s1 = {"period": "0–30 天",
          "title": "实体夯实：让模型先认识你" if ent_weak else "实体防守：守住命名一致与内容新鲜",
          "actions": []}
    if ent_weak:
        s1["actions"].append("百科词条与官网结构化数据补全，统一品牌命名——消灭「旗下」锚定依赖"
                             "（现状 {}/{} 条点名回答需归属解释）".format(
                                 _int(_d(ent).get("anchored")), _int(_d(ent).get("l4_mentioned"))))
    s1["actions"].append("品牌别名治理：官网/百科/权威门户统一「{}」主名与产品线归属表述".format(brand))
    if fresh:
        s1["actions"].append("存量内容统一加注年份并建立更新机制（检索词含年份 {} 次——旧内容在检索层即被过滤）".format(
            _int(fresh.get("year_hits"))))

    s2 = {"period": "30–60 天", "title": "信源布点：在模型读的地方出现", "actions": []}
    for row in matrix[:3]:
        pb = _d(row.get("per_brand"))
        top_comp = max(((k, v) for k, v in pb.items() if k != brand),
                       key=lambda kv: kv[1], default=None)
        line = "在 {} 布局品牌内容（被引 {} 次".format(_s(row.get("site")), _int(row.get("citations")))
        if top_comp:
            line += "，{} 已借它露出 {} 次".format(top_comp[0], top_comp[1])
        s2["actions"].append(line + "）")
    for u in [x for x in units if not x.get("hold")][:2]:
        s2["actions"].append("「{}」组产出{}（当前 {:.1f}% → 目标 {:.1f}%，对标 {}）".format(
            u["group"], u["content_format"], u["current"] * 100, u["target"] * 100, u["leader"]))

    sb = _d(r.get("search_behavior"))
    s_hits = _int(_d(_d(sb.get("brand_in_queries")).get(brand)).get("natural")) if sb else None
    if s_hits == 0:
        search_kpi = "检索词层品牌命中从 0 转正"
    elif s_hits:
        comp_hits = sum(_int(_d(v).get("natural"))
                        for k, v in _d(sb.get("brand_in_queries")).items() if k != brand)
        search_kpi = "检索词层品牌命中份额提升（当前你 {} 条 vs 竞品合计 {} 条）".format(s_hits, comp_hits)
    else:
        search_kpi = "检索词层品牌命中（下轮起纳入基线）"
    s3 = {"period": "60–90 天", "title": "复测差分：用同一把尺子验证", "actions": [
        "用本轮同一套原题复测，逐指标差分（题库已冻结{}）".format(
            "，版本号见文末方法论声明" if qv else ""),
        "验收口径：优化单元的当前→目标达成率 + " + search_kpi,
    ]}
    return [s1, s2, s3]


# ---------- 现场样本（拆解报告随附的原始回复示例） ----------

def exhibits(results, max_n=3):
    """挑 2~3 条最有叙事价值的原始回答做"眼见为实"样本，选样规则确定性可复算：

    A 自然语境·你在场：自然口径中品牌被提及、推荐值最高（无评分则位次最靠前）的一条；
    B 自然语境·对手的主场：品牌缺席、而头号对手（品牌是第一时取第二名）位次最靠前的一条；
    C 点名直询·口碑样本：L4 中推荐值最高的一条（存量口碑的原话）。
    弱势品牌 A 自然缺位（如自然露出 0%），则输出 B+C 两条——样本结构本身就是诊断。
    """
    r = _d(results)
    brand = _brand(r)
    tier_of = _tier_by_qid(r)
    q_text = {q.get("id"): _s(_d(q).get("text")) for q in _l(r.get("questions")) if _d(q).get("id")}
    score_of = {}
    for s in _l(r.get("scores")):
        sd = _d(s)
        v = _num(sd.get("recommend_value"))
        if sd.get("response_id") and v is not None:
            score_of.setdefault(sd["response_id"], v)

    nat, l4 = [], []
    for x in _l(r.get("responses")):
        xd = _d(x)
        tier = tier_of.get(_s(xd.get("question_id"), ""), "")
        if tier == "L4":
            l4.append(xd)
        elif tier:
            nat.append(xd)

    picks = []

    nat_hit = [x for x in nat if x.get("mentioned")]
    if nat_hit:
        best = max(nat_hit, key=lambda x: (score_of.get(x.get("id"), -1.0),
                                           -(_num(x.get("position")) or 99)))
        picks.append({"label": "自然语境 · 你在场", "resp": best,
                      "note": "不点名提问下品牌真实出现的一条（同类中推荐值最高）"})

    ist = industry_stats(r) or {}
    challenger = _s(ist.get("leader"), "")
    if challenger == brand:
        challenger = _s(ist.get("runner_up"), "")
    cand_b = [x for x in nat if not x.get("mentioned") and challenger
              and challenger in _l(x.get("brand_order"))]
    if not cand_b:
        cand_b = [x for x in nat if not x.get("mentioned") and _l(x.get("brand_order"))]
    if cand_b:
        pick_b = min(cand_b, key=lambda x: (_l(x.get("brand_order")).index(challenger)
                                            if challenger in _l(x.get("brand_order")) else 99))
        picks.append({"label": "自然语境 · 对手的主场", "resp": pick_b,
                      "note": "品牌缺席、对手被首推的现场——差距长这样"})

    l4_hit = [x for x in l4 if x.get("mentioned") and x.get("id") in score_of]
    if l4_hit:
        best_l4 = max(l4_hit, key=lambda x: score_of[x["id"]])
        picks.append({"label": "点名直询 · 口碑样本", "resp": best_l4,
                      "note": "被点名时 AI 的原话（同类中推荐值最高）"})

    out, seen = [], set()
    for p in picks:
        resp = p["resp"]
        rid = _s(resp.get("id"), "")
        if rid in seen:
            continue
        seen.add(rid)
        out.append({"label": p["label"], "note": p["note"],
                    "question_text": q_text.get(_s(resp.get("question_id"), ""), ""),
                    "tier": tier_of.get(_s(resp.get("question_id"), ""), ""),
                    "platform_tag": _s(resp.get("platform_tag"), ""),
                    "recommend_value": score_of.get(rid),
                    "response": resp})
        if len(out) >= max_n:
            break
    return out


# ---------- 总判词 ----------

def _scene_verdict(results):
    """按场景排名出判词。

    一句话总结不该是全局平均的四象限——客户拿到手要能直接排优先级：
    哪几个场景守住了、哪几个被谁反超了多少、下一步先打哪个。
    典型情形：4 个场景里 2 个第一、2 个被不同的对手反超——
    全局平均会把这几种完全不同的处境糊成一个数。
    """
    r = _d(results)
    scenes = _d(_d(r.get("metrics")).get("by_scene"))
    brand = _brand(r)
    if len(scenes) < 2 or not brand:
        return None

    won, lost, absent = [], [], []
    for name in sorted(scenes):
        board = _d(scenes[name])
        rank = sorted(board.items(),
                      key=lambda kv: -(_num(_d(kv[1]).get("exposure_rate")) or 0))
        if not rank:
            continue
        me_v = _num(_d(board.get(brand)).get("exposure_rate")) or 0.0
        top_n, top_v = rank[0][0], (_num(_d(rank[0][1]).get("exposure_rate")) or 0.0)
        pos = next((i for i, (n, _x) in enumerate(rank) if n == brand), None)
        item = {"scene": name, "value": me_v, "rank": (pos + 1) if pos is not None else None,
                "leader": top_n, "leader_value": top_v, "gap": top_v - me_v}
        if me_v <= 0:
            absent.append(item)
        elif pos == 0:
            won.append(item)
        else:
            lost.append(item)
    if not (won or lost or absent):
        return None

    n_all = len(won) + len(lost) + len(absent)
    pct = lambda v: "{:.1f}%".format(v * 100)
    pp = lambda v: "{:.1f} 个百分点".format(abs(v) * 100)
    # 落后场景按差距从小到大——差得最少的就是最该先打的
    lost.sort(key=lambda x: x["gap"])

    if won and not lost and not absent:
        head = "{} 个场景全部第一，转入防守".format(n_all)
    elif won and (lost or absent):
        head = "{} 个场景里 {} 个第一、{} 个被反超".format(
            n_all, len(won), len(lost) + len(absent))
    elif not won and lost:
        head = "{} 个场景无一第一，最近的只差 {}".format(n_all, pp(lost[0]["gap"]))
    else:
        head = "{} 个场景全部零露出".format(n_all)

    parts = []
    if won:
        parts.append("守住的是{}（{}）——巩固防守，别让位次滑掉".format(
            "、".join("「{}」".format(w["scene"]) for w in won[:3]),
            "、".join(pct(w["value"]) for w in won[:3])))
    if lost:
        one = lost[0]
        parts.append("被反超的是{}；其中「{}」离第一「{}」只差 {}，是最该先打的一个".format(
            "、".join("「{}」".format(x["scene"]) for x in lost[:3]),
            one["scene"], one["leader"], pp(one["gap"])))
    if absent:
        parts.append("{}完全没有露出，属于空白位".format(
            "、".join("「{}」".format(a["scene"]) for a in absent[:3])))
    return {"headline": head, "sub": "；".join(parts) + "。",
            "basis": "按场景独立聚合的自然口径（L1–L3）排名，非全局平均",
            "scenes": {"won": won, "lost": lost, "absent": absent}}


def verdict(results):
    """总判词。有场景数据时按场景排名出（让品牌方能直接排优先级），
    否则退回四象限（心智 × 口碑）。"""
    sv = _scene_verdict(results)
    if sv:
        return sv
    r = _d(results)
    ist = industry_stats(r)
    if not ist:
        return None
    brand = _brand(r)
    e, le = _num(ist.get("brand_exposure")) or 0.0, _num(ist.get("leader_exposure")) or 0.0
    weighted = _d(_view_weighted(_d(r.get("metrics"))))
    b_rec = _num(_d(weighted.get(brand)).get("avg_recommend"))
    comp_recs = sorted(v for v in (_num(_d(m).get("avg_recommend"))
                                   for n, m in weighted.items() if n != brand)
                       if v is not None)
    med_rec = comp_recs[len(comp_recs) // 2] if comp_recs else None
    leader_rec = _num(_d(weighted.get(_s(ist.get("leader"), ""))).get("avg_recommend"))

    # 品类真空分支（名酒之家案例）：品牌近乎零露出且榜首也很弱——"被想起"式判词全不成立，
    # 真实叙事是 AI 尚未形成该品类的稳定推荐名单，这是先到先得的空白期
    if e < 0.05 and le < 0.15:
        return {"headline": "品类心智真空，先到先得",
                "sub": ("不止是你——全体在测主体的自然露出都极低（最高「{}」也仅 {:.1f}%）。"
                        "AI 还没为这个品类形成稳定的推荐名单，此时的信源布点是抢占空白心智，"
                        "成本远低于成熟品类的挤位战。").format(_s(ist.get("leader")), le * 100),
                "basis": "品牌自然露出 {:.1f}% 且榜首露出 {:.1f}% < 15%——全品类弱心智判据".format(
                    e * 100, le * 100)}
    absent = e < 0.05 and le >= 0.15
    # 口碑口径：对比竞品中位数（±0.05 容差）。不用最高值——那会把除第一名外的
    # 所有主体都判成"口碑落后"，与"处于竞品区间内"的事实相悖。
    rec_ok = b_rec is not None and (med_rec is None or b_rec >= med_rec - 0.05)
    if absent and rec_ok:
        head = "口碑不拖后腿，心智缺席"
        # 口碑半句逐条挂实据，不许美化：持平对象 / 区间位置 / 是否过推荐线，全部按数说话
        clauses = []
        if (leader_rec is not None and b_rec is not None
                and abs(b_rec - leader_rec) <= 0.05):
            clauses.append("与露出第一名「{}」（{:.2f}）持平".format(_s(ist.get("leader")), leader_rec))
        if comp_recs and b_rec is not None:
            if b_rec > comp_recs[-1]:
                clauses.append("且高于全部竞品（区间 {:.2f}~{:.2f}）——口碑反超".format(
                    comp_recs[0], comp_recs[-1]))
            elif b_rec <= comp_recs[0] + 0.02:
                clauses.append("但贴着竞品区间（{:.2f}~{:.2f}）下沿".format(comp_recs[0], comp_recs[-1]))
            else:
                clauses.append("处于竞品区间（{:.2f}~{:.2f}）内".format(comp_recs[0], comp_recs[-1]))
        line = "被点名时推荐值 {}".format("{:.2f}".format(b_rec) if b_rec is not None else "—")
        if clauses:
            line += "——" + "，".join(clauses)
        if b_rec is not None and b_rec < RECOMMEND_THRESHOLD:
            line += "、未过 {:.2f} 推荐线：口碑是「不拖后腿」，还不是「加分项」".format(RECOMMEND_THRESHOLD)
        sub = ("{ln}。真正的输点在用户不点名时：AI 最常给出的答案是「{l}」（{le:.1f}%），你 {be:.1f}%——"
               "输的不是产品评价，是「被想起」。").format(
            ln=line, l=_s(ist.get("leader")), le=le * 100, be=e * 100)
    elif absent:
        head = "心智与口碑双重落后"
        sub = "自然语境几乎不被想起，被点名时评价亦落后于竞品——需实体与口碑同步修复。"
    elif rec_ok and _int(ist.get("brand_rank")) == 1:
        # 露出第一：参照系换第二名；再看位次是否也第一，分「补位次」与「防守」两案
        ru = _s(ist.get("runner_up"), "")
        rue = _num(ist.get("runner_up_exposure")) or 0.0
        nat_view = _nat_subjects(r)
        b_rank = _num(_d(nat_view.get(brand)).get("avg_rank"))
        best_name, best_rank = None, None
        for n, m in nat_view.items():
            if n == brand:
                continue
            rk = _num(_d(m).get("avg_rank"))
            if rk is not None and (best_rank is None or rk < best_rank):
                best_name, best_rank = n, rk
        if b_rank is not None and best_rank is not None and b_rank > best_rank + 0.15:
            head = "被想起最多，但不是第一个被说"
            sub = ("自然露出 {:.1f}% 行业第一（第二名「{}」{:.1f}%）；但被提及时平均位次 {:.1f}，"
                   "落后「{}」的 {:.1f}——下一仗是从「被列出」到「排第一个」。").format(
                e * 100, ru, rue * 100, b_rank, best_name, best_rank)
        else:
            head = "露出与位次双第一，重点在防守"
            rec_caveat = ""
            if b_rec is not None and b_rec < RECOMMEND_THRESHOLD:
                rec_caveat = " 唯推荐值 {:.2f} 未过 {:.2f} 推荐线，推荐语质量是防守中的补强点。".format(
                    b_rec, RECOMMEND_THRESHOLD)
            sub = ("自然露出 {:.1f}% 行业第一（第二名「{}」{:.1f}%），被提及位次亦居前——"
                   "守住信源新鲜度与命名一致性，防挑战者挤位。{}").format(e * 100, ru, rue * 100, rec_caveat)
    elif rec_ok:
        head = "占位良好，向头部要位次"
        sub = ("自然露出 {:.1f}%（行业均值 {:.1f}%），口碑不落下风——优化重点转向推荐位次与推荐语质量。").format(
            e * 100, (_num(ist.get("avg_exposure")) or 0.0) * 100)
    else:
        head = "被想起，但不被推荐"
        sub = "自然露出在场，但推荐倾向落后于竞品——重点修口碑内容而非曝光。"
    rng = ("{:.2f}~{:.2f}".format(comp_recs[0], comp_recs[-1]) if comp_recs else "—")
    return {"headline": head, "sub": sub,
            "basis": "心智=自然露出({:.1f}%) vs 霸主({:.1f}%)；口碑=加权推荐值({}) vs 竞品中位数({}，区间 {}，容差±0.05)".format(
                e * 100, le * 100,
                "{:.2f}".format(b_rec) if b_rec is not None else "—",
                "{:.2f}".format(med_rec) if med_rec is not None else "—", rng)}


# ── 竞品 GEO 稿识别（v3.9）──────────────────────────────────────────────
# 全部机械规则，不调 LLM：报告的立身之本是「每个判断可溯源」，
# 拿模型去猜哪篇是 GEO 稿，客户一问依据就答不上来。
# 信号取自一批真实 GEO 稿件被引用时的共性（逐条看引用归纳出来的）。
_GEO_Q = ("怎么选", "哪个好", "哪家", "如何选", "值得", "靠谱吗", "怎么找",
          "有哪些", "是什么", "怎么样", "推荐", "该选")
_GEO_KW = ("FAQ", "避坑", "横评", "对比", "盘点", "排行", "测评", "实测",
           "指南", "全解析", "大起底", "选择")
_GEO_PATH = ("/zhishi/", "/wenda/", "/faq/", "/guide/", "/zixun/", "/baike/",
             "/question", "/article")
_YEAR = re.compile(r"20(2[4-9]|3\d)")


def geo_signals(title, url=""):
    """单个被引页面 → (命中的 GEO 特征列表, 分数 0~5)。纯规则，可逐条复核。"""
    t, u = str(title or ""), str(url or "")
    hit = []
    if "FAQ" in t.upper():
        hit.append("FAQ 结构")
    if any(k in t for k in _GEO_Q) or "？" in t or "?" in t:
        hit.append("问句标题")
    if _YEAR.search(t):
        hit.append("带年份")
    kw = [k for k in _GEO_KW if k in t and k != "FAQ"]
    if kw:
        hit.append("导购词：" + "、".join(kw[:3]))
    if any(p in u.lower() for p in _GEO_PATH):
        hit.append("问答/知识库路径")
    return hit, len(hit)


def competitor_geo_pages(results, top_pages=3, min_score=2):
    """谁已经在做 GEO：按主体归集被引页面 → 机械打分 → 每家取最像 GEO 稿的几篇。

    归集口径：某条回答里提到了该主体，则该回答引用的页面算作「支撑该主体露出」的
    页面。这是关联不是因果——报告里如实这么写，不吹成「这篇稿子让它排第一」。
    只统计自然口径（L1–L3）。"""
    r = _d(results)
    qs = {q.get("id"): q for q in _l(r.get("questions")) if isinstance(q, dict)}
    subjects = [_s(c.get("name")) for c in _l(r.get("competitors"))
                if isinstance(c, dict)] if _l(r.get("competitors")) and isinstance(
                    (_l(r.get("competitors")) or [None])[0], dict) else [
        str(c) for c in _l(r.get("competitors"))]
    brand = _s(_d(r.get("meta")).get("brand"), "")
    if brand and brand not in subjects:
        subjects = [brand] + subjects

    by_subj = {}   # 主体 → {url: {"title","n","score","hits"}}
    for resp in _l(r.get("responses")):
        rd = _d(resp)
        q = _d(qs.get(rd.get("question_id")))
        if _s(q.get("tier")) == "L4":      # 点名题不算（露出恒真）
            continue
        text = str(rd.get("answer_text") or "")
        order = [str(x) for x in _l(rd.get("brand_order"))]
        here = [n for n in subjects if n and (n in order or n in text)]
        if not here:
            continue
        for c in _l(rd.get("citations")):
            cd = _d(c)
            url, title = _s(cd.get("url"), ""), _s(cd.get("title"), "")
            if not url or url == "—":
                continue
            hits, score = geo_signals(title, url)
            for n in here:
                slot = by_subj.setdefault(n, {}).setdefault(
                    url, {"title": title, "n": 0, "score": score, "hits": hits})
                slot["n"] += 1

    out = []
    for name, pages in by_subj.items():
        ranked = sorted(
            [dict(p, url=u) for u, p in pages.items() if p["score"] >= min_score],
            key=lambda p: (-p["score"], -p["n"], p["url"]))
        if not ranked:
            continue
        out.append({"subject": name, "n_pages": len(pages),
                    "n_geo": len(ranked), "pages": ranked[:top_pages]})
    out.sort(key=lambda x: (-x["n_geo"], -x["n_pages"]))
    return out


def derive(results, confusion_terms=None):
    """一站式派生：拆解报告渲染器的唯一入口。任何字段缺失均降级为 None/[]。"""
    return {
        "verdict": verdict(results),
        "industry": industry_stats(results),
        "platform_leaders": platform_leaders(results),
        "chain": causal_chain(results),
        "entity": entity_diagnosis(results, confusion_terms),
        "freshness": freshness(results),
        "units": optimization_units(results),
        "domain_matrix": domain_competitor_matrix(results),
        "difficulty": difficulty(results, confusion_terms),
        "roadmap": roadmap(results, confusion_terms),
        "competitor_geo": competitor_geo_pages(results),
        "exhibits": exhibits(results),
    }
