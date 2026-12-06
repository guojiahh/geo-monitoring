#!/usr/bin/env python3
"""W3 指标：品牌提及/排名提取 + 聚合。零依赖 stdlib，不做任何网络调用。

约定（与 fixtures/results.sample.json 契约对齐）：
- 别名匹配大小写不敏感（casefold）；同品牌多个别名命中只算一次，取**最早出现位置**。
- brand_order 按品牌在文本中首次出现位置升序；并列时按 all_brands 传入顺序（稳定排序）。
- 未提及 position=None——未提及≠0分排名，聚合时直接不进 avg_rank 样本。
- 空白/空字符串别名一律忽略（否则空串会在位置 0 假命中）。
"""


def _first_pos(text_cf, names):
    """names 中任一名称在 text_cf（已 casefold）中的最早出现位置；都未命中返回 None。"""
    best = None
    for name in names or []:
        alias = str(name).strip().casefold()
        if not alias:
            continue
        idx = text_cf.find(alias)
        if idx >= 0 and (best is None or idx < best):
            best = idx
    return best


def mention_and_rank(answer_text, aliases, all_brands):
    """提及判定 + 推荐序列位次。

    all_brands: {品牌名: [别名列表]}；品牌名本身也视作隐式别名。
    返回 {"mentioned": bool, "position": int|None, "brand_order": [str]}：
    - brand_order：出现过的品牌按首次出现位置升序；
    - position：aliases 对应目标品牌在 brand_order 中的 1-based 位次；
      目标不在 all_brands 时按其首现位置插入虚拟位次（不改变 brand_order）。
    """
    text_cf = str(answer_text or "").casefold()
    all_brands = all_brands or {}

    hits = []  # [(first_pos, brand)]，dict 顺序 + 稳定排序处理并列
    for brand, brand_aliases in all_brands.items():
        pos = _first_pos(text_cf, list(brand_aliases or []) + [brand])
        if pos is not None:
            hits.append((pos, brand))
    hits.sort(key=lambda t: t[0])
    brand_order = [b for _, b in hits]

    target_pos = _first_pos(text_cf, aliases)
    mentioned = target_pos is not None
    position = None
    if mentioned:
        alias_set = {str(a).strip().casefold() for a in (aliases or []) if str(a).strip()}
        target_brand = None
        for brand, brand_aliases in all_brands.items():
            names = {str(x).strip().casefold() for x in list(brand_aliases or []) + [brand]}
            if names & alias_set:
                target_brand = brand
                break
        if target_brand is not None and target_brand in brand_order:
            position = brand_order.index(target_brand) + 1
        else:
            # 目标品牌不在 all_brands（或其登记别名未命中）：按首现位置算虚拟位次
            position = 1 + sum(1 for p, _ in hits if p < target_pos)
    return {"mentioned": mentioned, "position": position, "brand_order": brand_order}


def _locate(response, alias_set):
    """单条 response 上定位目标品牌，返回 (mentioned, position)。

    位次只认 brand_order（casefold 精确匹配品牌名）；brand_order 未收录但
    answer_text 文本命中时算提及、位次未知（position=None，符合
    「avg_rank 只对 mentioned 且 position 非空求均值」）。两者都缺时信任
    上游已算好的 mentioned/position 字段。
    """
    order = response.get("brand_order")
    if order:
        for i, brand in enumerate(order):
            if str(brand).strip().casefold() in alias_set:
                return True, i + 1
    text_cf = str(response.get("answer_text") or "").casefold()
    if text_cf and any(a in text_cf for a in alias_set):
        return True, None
    if order is None and "answer_text" not in response:
        return bool(response.get("mentioned")), response.get("position")
    return False, None


OUTCOME_ORDER = ("未露出", "提及·未推荐", "提及·推荐", "提及·未评")
RECOMMEND_THRESHOLD = 0.6  # 推荐/未推荐分界（rubric 0.5=仅中性提及，0.8=正面推荐）


def outcome_dist(responses, scores, aliases, threshold=RECOMMEND_THRESHOLD):
    """四态结局分布：每条回答对该主体归入且仅归入一态。

    未露出=未提及；提及·推荐=评审 recommend_value≥threshold；
    提及·未推荐=评审值<threshold；提及·未评=提及但无有效评分（评审失败/缺档）。
    scores 只传该主体自己的评分（与 aggregate 同一隔离约定）。
    返回 {"n", "threshold", 各态计数}——比例由调用方按 n 换算，避免四舍五入不闭合。
    """
    alias_set = {str(a).strip().casefold() for a in (aliases or []) if str(a).strip()}
    score_of = {}
    for s in scores or []:
        v = s.get("recommend_value")
        if (s.get("response_id") is not None
                and isinstance(v, (int, float)) and not isinstance(v, bool)):
            score_of.setdefault(s["response_id"], float(v))

    dist = {k: 0 for k in OUTCOME_ORDER}
    n = 0
    for r in responses or []:
        n += 1
        mentioned, _ = _locate(r, alias_set)
        if not mentioned:
            dist["未露出"] += 1
            continue
        v = score_of.get(r.get("id"))
        if v is None:
            dist["提及·未评"] += 1
        elif v >= threshold:
            dist["提及·推荐"] += 1
        else:
            dist["提及·未推荐"] += 1
    dist["n"] = n
    dist["threshold"] = threshold
    return dist


def aggregate(responses, scores, aliases):
    """聚合三指标。responses 形如 results.sample.json 的 responses 数组。

    - exposure_rate：mentioned 的比例，保留 4 位小数（n=0 时为 0.0）；
    - avg_rank：只对 mentioned 且 position 非空的样本求均值，样本为空返回 None；
    - avg_recommend：scores 里 response_id 能关联到**已提及** response 的
      recommend_value 均值，样本为空返回 None（未提及≠0分）。
      注意：scores 应只传该品牌（subject）自己的评分记录，评分不带品牌字段，
      跨品牌混传由调用方负责隔离。
    """
    responses = list(responses or [])
    alias_set = {str(a).strip().casefold() for a in (aliases or []) if str(a).strip()}
    n = len(responses)

    mentioned_ids, ranks, n_mentioned = set(), [], 0
    for r in responses:
        mentioned, position = _locate(r, alias_set)
        if not mentioned:
            continue
        n_mentioned += 1
        if r.get("id") is not None:
            mentioned_ids.add(r["id"])
        if position is not None:
            ranks.append(position)

    recs = []
    for s in scores or []:
        v = s.get("recommend_value")
        if (s.get("response_id") in mentioned_ids
                and isinstance(v, (int, float)) and not isinstance(v, bool)):
            recs.append(float(v))

    return {
        "exposure_rate": round(n_mentioned / n, 4) if n else 0.0,
        "avg_rank": round(sum(ranks) / len(ranks), 4) if ranks else None,
        "avg_recommend": round(sum(recs) / len(recs), 4) if recs else None,
        "n": n,
    }
