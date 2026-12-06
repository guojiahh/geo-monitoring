#!/usr/bin/env python3
"""W7 权重合成：分平台指标 → 按 config 权重合成展示层加权数。零第三方依赖。

合成规则（加权只做展示层，分平台明细永远保留）：
- exposure_rate：对**持有该主体**的平台按 weight 加权平均（round 4 位小数）；
  平台权重和为 1 时即普通加权平均，某平台缺该主体时权重重归一。
- avg_rank / avg_recommend：只对**该指标非 None** 的平台加权且权重重归一
  （sum(w_i*v_i)/sum(w_i)），全 None → None；不强制截断小数。
  重归一的含义：某平台没测出该指标（如全程未提及 → avg_rank=None）时，
  它不该把均值拖向 0，而是把它的权重按比例摊给有数的平台。
- n：各平台样本量之和（展示"总调用口径"）。

by_tier 约定：subjects（{主体名: 别名列表}）的**第一个键视为目标品牌**——
scores 只归目标品牌（与 run.py 的 scores 关联规则一致），竞品一律传空列表。
"""
from . import metrics


def _subject_scores(scores, name, brand):
    """scores 兼容两种形态：dict={主体:评分列表}（按主体隔离）；list=仅目标品牌（旧约定）。"""
    if isinstance(scores, dict):
        return scores.get(name, [])
    return scores if name == brand else []


def _num(v):
    """真数字（排除 bool）→ float，其余 → None。"""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)


def _wavg(pairs):
    """pairs=[(weight, value)] → sum(w*v)/sum(w)（权重重归一）；空/零权重 → None。"""
    total_w = sum(w for w, _ in pairs)
    if not pairs or total_w <= 0:
        return None
    return sum(w * v for w, v in pairs) / total_w


def combine(by_platform, platforms):
    """{tag: {subject: {exposure_rate,avg_rank,avg_recommend,n}}} → {subject: 加权}。

    platforms=[{tag,weight,...}]；主体顺序按 platforms 顺序首见，保输出稳定。
    """
    by_platform = by_platform or {}
    subjects = []
    for p in platforms:
        for name in (by_platform.get(p["tag"]) or {}):
            if name not in subjects:
                subjects.append(name)

    out = {}
    for name in subjects:
        held = []  # [(weight, 该平台该主体的指标 dict)]
        for p in platforms:
            m = (by_platform.get(p["tag"]) or {}).get(name)
            if isinstance(m, dict):
                held.append((_num(p.get("weight")) or 0.0, m))

        exp = _wavg([(w, _num(m.get("exposure_rate")))
                     for w, m in held if _num(m.get("exposure_rate")) is not None])
        rank = _wavg([(w, _num(m.get("avg_rank")))
                      for w, m in held if _num(m.get("avg_rank")) is not None])
        rec = _wavg([(w, _num(m.get("avg_recommend")))
                     for w, m in held if _num(m.get("avg_recommend")) is not None])
        out[name] = {
            "exposure_rate": round(exp, 4) if exp is not None else 0.0,
            "avg_rank": rank,
            "avg_recommend": rec,
            "n": sum(int(_num(m.get("n")) or 0) for _, m in held),
        }
    return out


def by_tier(questions, responses, scores, subjects, platforms):
    """分层视图：{tier: {subject: 加权指标}}。

    对每层的问题子集：先按平台分别 metrics.aggregate，再 combine 权重合成。
    subjects={主体名: 别名列表}，第一个键=目标品牌（scores 只归它，竞品传空）；
    层键按字典序输出（L1<L2<L3<L4 天然成立）。
    """
    subjects = subjects or {}
    subj_names = list(subjects)
    brand = subj_names[0] if subj_names else None

    tier_qids = {}  # tier -> set(question_id)
    for q in questions or []:
        if not isinstance(q, dict):
            continue
        tier = str(q.get("tier") or "").strip()
        if tier:
            tier_qids.setdefault(tier, set()).add(q.get("id"))

    out = {}
    for tier in sorted(tier_qids):
        qids = tier_qids[tier]
        tier_rs = [r for r in (responses or []) if r.get("question_id") in qids]
        bp = {}
        for p in platforms:
            tag = p["tag"]
            plat_rs = [r for r in tier_rs if r.get("platform_tag") == tag]
            bp[tag] = {
                name: metrics.aggregate(
                    plat_rs,
                    _subject_scores(scores, name, brand),
                    list(subjects[name] or []) + [name])
                for name in subj_names
            }
        out[tier] = combine(bp, platforms)
    return out


def by_bucket(questions, responses, scores, subjects, platforms, bucket_of):
    """通用分桶视图：{bucket: {subject: 加权指标}}（by_tier 的泛化，v2.2 意图分组用）。

    bucket_of(question) -> str|None；返回 None 的问题不参与任何桶（如 L4 剔除）。
    桶顺序=问题列表中的首见顺序（意图组按决策阶段排列时天然稳定）。
    聚合规则与 by_tier 完全一致：每桶先分平台 metrics.aggregate，再 combine。
    """
    subjects = subjects or {}
    subj_names = list(subjects)
    brand = subj_names[0] if subj_names else None

    bucket_qids = {}  # bucket -> set(question_id)，插入序即输出序
    for q in questions or []:
        if not isinstance(q, dict):
            continue
        bucket = bucket_of(q)
        if bucket:
            bucket_qids.setdefault(str(bucket), set()).add(q.get("id"))

    out = {}
    for bucket, qids in bucket_qids.items():
        b_rs = [r for r in (responses or []) if r.get("question_id") in qids]
        bp = {}
        for p in platforms:
            tag = p["tag"]
            plat_rs = [r for r in b_rs if r.get("platform_tag") == tag]
            bp[tag] = {
                name: metrics.aggregate(
                    plat_rs,
                    _subject_scores(scores, name, brand),
                    list(subjects[name] or []) + [name])
                for name in subj_names
            }
        out[bucket] = combine(bp, platforms)
    return out


def natural(questions, responses, scores, subjects, platforms, tier_weights=None):
    """自然口径视图（剔除 L4 点名题）：{"by_platform", "weighted"[, "tier_weights"]}。

    动机：L4 点名提问下品牌几乎必然作为回答主体首位出现，其露出/位次是恒真值，
    混入整体会制造"排名 1.0"式的空心指标。头部指标应只看 L1~L3 自然语境。
    题库不带 tier（v1 数据）时返回 None，调用方自行回退全口径。

    tier_weights（v2.6 可选，如 {"L1":0.5,"L2":0.3,"L3":0.2} 上游递减）：
    默认 None = 按回答条数自然合并（层配额隐式决定权重）；给定时改为
    先按层聚合、再按层权重合成——L1 泛需求是最上游的心智信号，不该因为
    配额少就被 L2/L3 的样本量稀释。缺数层权重重归一，公式随视图落盘。
    """
    subjects = subjects or {}
    subj_names = list(subjects)
    brand = subj_names[0] if subj_names else None

    tier_qids, has_tier = {}, False
    for q in questions or []:
        if not isinstance(q, dict):
            continue
        tier = str(q.get("tier") or "").strip()
        if tier:
            has_tier = True
            if tier != "L4":
                tier_qids.setdefault(tier, set()).add(q.get("id"))
    if not has_tier or not tier_qids:
        return None

    nat_qids = set().union(*tier_qids.values())
    nat_rs = [r for r in (responses or []) if r.get("question_id") in nat_qids]

    bp = {}
    for p in platforms:
        tag = p["tag"]
        plat_rs = [r for r in nat_rs if r.get("platform_tag") == tag]
        if not tier_weights:
            bp[tag] = {
                name: metrics.aggregate(
                    plat_rs,
                    _subject_scores(scores, name, brand),
                    list(subjects[name] or []) + [name])
                for name in subj_names
            }
            continue
        # 层加权路径：逐层聚合 → 按层权重合成（缺数层重归一）
        plat_out = {}
        for name in subj_names:
            als = list(subjects[name] or []) + [name]
            sc = _subject_scores(scores, name, brand)
            per_tier = {}
            for tier, qids in tier_qids.items():
                t_rs = [r for r in plat_rs if r.get("question_id") in qids]
                if t_rs:
                    per_tier[tier] = metrics.aggregate(t_rs, sc, als)
            exp = _wavg([(float(tier_weights.get(t, 0)), _num(m.get("exposure_rate")) or 0.0)
                         for t, m in per_tier.items() if tier_weights.get(t)])
            rank = _wavg([(float(tier_weights.get(t, 0)), _num(m.get("avg_rank")))
                          for t, m in per_tier.items()
                          if tier_weights.get(t) and _num(m.get("avg_rank")) is not None])
            rec = _wavg([(float(tier_weights.get(t, 0)), _num(m.get("avg_recommend")))
                         for t, m in per_tier.items()
                         if tier_weights.get(t) and _num(m.get("avg_recommend")) is not None])
            plat_out[name] = {
                "exposure_rate": round(exp, 4) if exp is not None else 0.0,
                "avg_rank": rank, "avg_recommend": rec,
                "n": sum(int(m.get("n") or 0) for m in per_tier.values()),
            }
        bp[tag] = plat_out
    out = {"by_platform": bp, "weighted": combine(bp, platforms)}
    if tier_weights:
        out["tier_weights"] = {str(k): float(v) for k, v in tier_weights.items()}
    return out
