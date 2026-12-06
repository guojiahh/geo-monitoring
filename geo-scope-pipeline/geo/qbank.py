#!/usr/bin/env python3
"""① qbank 段：超生汰选出题闸。零依赖 stdlib。

v2 防引导设计（问题梯度）：生成端"超生"~160 候选（带 L1~L4
层标注），本模块只负责"汰选"——机械闸逐道执行并全程留痕，把题库公平性从人品
问题变成机器闸门问题（v1 教训：题干里写着卖点词去问，测出 90%/1.3 的满分数据，
好到没有优化空间可卖）。

闸序（prune）：
  ① 黑名单/品牌词违规（仅 L1~L3）剔除——卖点词黑名单 = 本品牌 brand_traits ∪
     全体竞品 traits（trait_blacklist），拿着答案找问题的题在此出局；
  ② 近重复剔除——去空白/标点后字符 3-gram Jaccard ≥ 0.6 视为重复，保留先出现者；
  ③ L3 缺 source_concern 剔除——场景约束必须逐字溯源到画像 concerns；
  ③.5 可注入 LLM 引导性闸（llm=None 时跳过，测试不联网；只审 L1~L3）；
  ④ 配额裁剪——超额层按"画像覆盖均衡"保留：反复从层内占比最多的画像里删
     最晚出现的一题，直到等于配额。

每条被删题记 {"id","text","tier","gate","reason"}，真实汰选日志随报告交付，
是可展示的方法论本身。

品牌零硬编码：品牌词/卖点词全部由调用方注入（config + research.json）。
直接运行本模块 = 用真实候选 + 真实配置跑一遍闸，产出终库与汰选日志：
    python3 -m geo.qbank
"""
import json
import re
from collections import Counter
from pathlib import Path

from . import intents

VALID_TIERS = ("L1", "L2", "L3", "L4")
NO_BRAND_TIERS = ("L1", "L2", "L3")   # 品牌词与卖点词禁入层
DUP_THRESHOLD = 0.6                   # 3-gram Jaccard 近重复硬闸（≥即杀）
SOFT_DUP_THRESHOLD = 0.30             # 软区下限：[0.30,0.60) 仅在层超额时让位（v2.6）
INTENT_TOL = 0.10                     # 意图轴配比容差（v3.4）：±10 个百分点
TRACK_TOL = 0.12                      # 赛道轴容差（v3.5）：赛道题源更稀薄，放宽两个点
UNTRACKED = "未分类"                   # 赛道缺失归组名
LLM_LEADING_THRESHOLD = 0.6           # LLM 引导性分数阈值

_STRIP_RE = re.compile(r"[^0-9A-Za-z一-鿿]+")


def _norm(text):
    """去空白/标点：仅保留中英文与数字。"""
    return _STRIP_RE.sub("", str(text or ""))


def _grams(text, n=3):
    t = _norm(text)
    if not t:
        return set()
    if len(t) < n:
        return {t}
    return {t[i:i + n] for i in range(len(t) - n + 1)}


def _jaccard(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _hit(text, terms):
    """text 命中的第一个词（terms 按给定顺序扫描，保证报错确定性）；无命中 → None。"""
    for t in terms:
        if t and t in text:
            return t
    return None


def trait_blacklist(research):
    """卖点词黑名单 = 本品牌 brand_traits ∪ 全体竞品 traits（去空白）。"""
    words = list(research.get("brand_traits") or [])
    for c in research.get("competitors") or []:
        if isinstance(c, dict):
            words.extend(c.get("traits") or [])
    return {str(w).strip() for w in words if str(w).strip()}


def load_bank(path):
    """读题库/候选文件 → list[dict]。顶层非数组直接抛异常。"""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("题库文件顶层必须是数组")
    return data


def track_of(question):
    """question dict → 赛道名（业务线）。缺失归「未分类」。

    赛道轴与意图轴的差别：意图分组是固定五组的机械规则，赛道是**逐品牌动态**的
    业务线（例如家政平台的 安装/维修/清洗），由调研阶段产出、出题时逐题打标。
    同一品牌在不同业务线上的表现可以天差地别（某条线 78%、另一条线 0%），
    混在一起的总数会掩盖这一点。"""
    if isinstance(question, dict):
        t = str(question.get("track") or "").strip()
        if t:
            return t
    return UNTRACKED


def mix_targets_for(mix, n_total):
    """通用配比 → 目标数分配（最大余数法，和恒等于 n_total）。

    意图轴走 intents.mix_targets（组名固定、可校验）；赛道轴组名是动态的，
    走本函数的通用分支。"""
    if not mix or n_total <= 0:   # 空 dict 视同未配置（空集是任何集合的子集，
        return {}                 # 不加这道防御会误入意图分支并抛「全为 0」）
    if isinstance(mix, str) or set(mix) <= set(intents.GROUP_NAMES):
        return intents.mix_targets(mix, n_total)
    vals = {str(k): max(0.0, float(v or 0)) for k, v in dict(mix).items()}
    total = sum(vals.values())
    if total <= 0:
        raise ValueError("配比全为 0")
    raw = {k: v / total * n_total for k, v in vals.items()}
    base = {k: int(v) for k, v in raw.items()}
    rest = n_total - sum(base.values())
    for k in sorted(raw, key=lambda x: (-(raw[x] - base[x]), x))[:max(0, rest)]:
        base[k] += 1
    return base


def intent_distribution(qs):
    """L1~L3 题的意图分组实测分布 → (counts, n)。L4 点名题按定义不参与。"""
    pool = [q for q in qs if isinstance(q, dict) and q.get("tier") in NO_BRAND_TIERS]
    return Counter(intents.group_of(q) for q in pool), len(pool)


def track_distribution(qs):
    """L1~L3 题的赛道实测分布 → (counts, n)。"""
    pool = [q for q in qs if isinstance(q, dict) and q.get("tier") in NO_BRAND_TIERS]
    return Counter(track_of(q) for q in pool), len(pool)


def validate_bank(qs, quota, blacklist, brand_words=(), intent_mix=None,
                  intent_tol=INTENT_TOL, track_mix=None, track_tol=TRACK_TOL):
    """校验梯度题库，返回错误消息列表；空列表 = 合法。

    规则：id 唯一；tier ∈ L1~L4 且各层数量 = quota；L1~L3 题面不含任何品牌词或
    黑名单卖点词；L4 必含品牌词；L3 必有非空 source_concern；text 非空且无重复；
    persona 非空。

    给了 intent_mix 时追加意图轴校验（v3.4）：L1~L3 各意图组实测占比与目标占比
    的偏离不得超过 intent_tol。意图轴此前只做事后切片、出题时无人管控，实跑会
    偏科到 选购 52%/价格 6%——而分意图的竞争格局往往完全不同，配比失控等于
    数字失控。容差存在的理由：候选池本身可能凑不出某一组，硬卡会让整包报废。
    """
    if not isinstance(qs, list):
        return ["题库必须是 list"]

    errors = []
    seen_ids = set()
    texts = []
    tier_counts = Counter()
    bl = sorted({str(w).strip() for w in blacklist if str(w).strip()})
    bw = [str(w) for w in brand_words if str(w).strip()]

    for i, q in enumerate(qs):
        tag = f"第{i + 1}条"
        if not isinstance(q, dict):
            errors.append(f"{tag}: 不是对象")
            continue

        qid = str(q.get("id") or "").strip()
        if not qid:
            errors.append(f"{tag}: id 为空")
        elif qid in seen_ids:
            errors.append(f"{tag}: id 重复: {qid}")
        else:
            seen_ids.add(qid)
            tag = qid

        tier = q.get("tier")
        if tier not in VALID_TIERS:
            errors.append(f"{tag}: tier 非法: {tier!r}（须为 L1~L4）")
        else:
            tier_counts[tier] += 1

        text = str(q.get("text") or "").strip()
        if not text:
            errors.append(f"{tag}: text 为空")
        else:
            texts.append(text)
            if tier in NO_BRAND_TIERS:
                w = _hit(text, bw)
                if w:
                    errors.append(f"{tag}: {tier} 题面不得出现品牌词「{w}」")
                t = _hit(text, bl)
                if t:
                    errors.append(f"{tag}: {tier} 题面不得出现卖点词「{t}」")
            elif tier == "L4" and bw and not _hit(text, bw):
                errors.append(f"{tag}: L4 品牌直询题必须点名品牌")

        if tier == "L3" and not str(q.get("source_concern") or "").strip():
            errors.append(f"{tag}: L3 缺 source_concern（场景约束必须可溯源到画像 concerns）")

        if not str(q.get("persona") or "").strip():
            errors.append(f"{tag}: persona 为空")

    for tier in sorted(set(quota) | set(tier_counts)):
        want, got = quota.get(tier, 0), tier_counts.get(tier, 0)
        if want != got:
            errors.append(f"{tier} 配额不符：应 {want} 题，实际 {got} 题")

    if len(set(texts)) != len(texts):
        errors.append(f"text 有重复：去重后 {len(set(texts))} / {len(texts)} 条")

    if intent_mix:
        norm = intents.normalize_mix(intent_mix)
        icounts, n13 = intent_distribution(qs)
        if n13:
            for g in intents.GROUP_NAMES:
                got, want = icounts.get(g, 0) / n13, norm[g]
                if abs(got - want) > intent_tol:
                    errors.append(
                        "意图配比偏离：「{}」实际 {:.0%}（{}/{} 题）vs 目标 {:.0%}，"
                        "超出容差 ±{:.0%}".format(g, got, icounts.get(g, 0), n13,
                                                  want, intent_tol))

    if track_mix:
        tcounts, n13 = track_distribution(qs)
        if n13:
            tgt = mix_targets_for(track_mix, n13)
            for name in sorted(set(tgt) | set(tcounts)):
                got = tcounts.get(name, 0) / n13
                want = tgt.get(name, 0) / n13
                if abs(got - want) > track_tol:
                    errors.append(
                        "赛道配比偏离：「{}」实际 {:.0%}（{}/{} 题）vs 目标 {:.0%}，"
                        "超出容差 ±{:.0%}".format(name, got, tcounts.get(name, 0), n13,
                                                  want, track_tol))

    return errors


def _llm_leading(llm, q):
    """LLM 引导性判定，返回 (是否引导, 理由)。

    契约：llm(prompt)->str，期望 JSON {"leading": true|false, "reason": "..."}
    或 {"leading_score": 0~1}；也接受裸数字字符串（≥阈值判引导）。
    解析失败一律放行——机械闸兜底，LLM 闸只做增量收紧。
    """
    prompt = (
        "你是 GEO 题库的引导性审查员。下面这道题将拿去问 AI 助手做品牌露出摸底，"
        "若题面暗含某家机构的差异化卖点（授课形态/师资/价格等定位词），"
        "会导致回答天然偏向该机构，测出来的就不是真实露出率。"
        '判断其是否存在这种引导性，只输出 JSON：{"leading": true|false, "reason": "一句话理由"}\n'
        f"题目：{q.get('text')}"
    )
    raw = llm(prompt)
    try:
        data = json.loads(str(raw).strip())
    except (ValueError, TypeError):
        try:
            return float(str(raw).strip()) >= LLM_LEADING_THRESHOLD, "score"
        except (ValueError, TypeError):
            return False, "响应不可解析，默认放行"
    if isinstance(data, dict):
        if data.get("leading") is True:
            return True, str(data.get("reason") or "")
        score = data.get("leading_score", data.get("score"))
        if score is not None:
            try:
                s = float(score)
            except (ValueError, TypeError):
                return False, ""
            if s >= LLM_LEADING_THRESHOLD:
                return True, f"leading_score={s:g}"
    return False, ""


def prune(candidates, research, quota, brand_words=(), llm=None,
          intent_mix=None, track_mix=None):
    """机械闸顺序汰选，返回 (kept, prune_log)。

    kept 保持候选原顺序、条目原样（id 不改，重编号由调用方负责）；
    prune_log 每条 {"id","text","tier","gate","reason"}。
    """
    blacklist = sorted(trait_blacklist(research))
    bw = [str(w) for w in brand_words if str(w).strip()]
    log = []

    def kill(q, gate, reason):
        log.append({"id": q.get("id"), "text": q.get("text"),
                    "tier": q.get("tier"), "gate": gate, "reason": reason})

    # ① 黑名单/品牌词违规（仅 L1~L3）
    stage = []
    for q in candidates:
        text = str(q.get("text") or "")
        if q.get("tier") in NO_BRAND_TIERS:
            w = _hit(text, bw)
            if w:
                kill(q, "brand_word", f"品牌词违规：L1~L3 题面出现「{w}」")
                continue
            t = _hit(text, blacklist)
            if t:
                kill(q, "blacklist",
                     f"卖点词违规：题面出现黑名单词「{t}」（拿着答案找问题）")
                continue
        stage.append(q)

    # ② 近重复（全库比对，保留先出现者）
    kept, grams_seen = [], []
    for q in stage:
        g = _grams(q.get("text"))
        dup_of, dup_j = None, 0.0
        for prev, pg in grams_seen:
            j = _jaccard(g, pg)
            if j >= DUP_THRESHOLD and j > dup_j:
                dup_of, dup_j = prev, j
        if dup_of is not None:
            kill(q, "near_duplicate",
                 f"近重复：与 {dup_of.get('id')}「{dup_of.get('text')}」"
                 f"3-gram Jaccard={dup_j:.2f} ≥ {DUP_THRESHOLD}，保留先出现者")
        else:
            kept.append(q)
            grams_seen.append((q, g))
    stage = kept

    # ③ L3 缺 source_concern
    kept = []
    for q in stage:
        if q.get("tier") == "L3" and not str(q.get("source_concern") or "").strip():
            kill(q, "missing_source_concern",
                 "L3 缺 source_concern：场景约束无法溯源到画像 concerns")
        else:
            kept.append(q)
    stage = kept

    # ③.5 可注入 LLM 引导性闸（llm=None 跳过；只审 L1~L3）
    if llm is not None:
        kept = []
        for q in stage:
            if q.get("tier") in NO_BRAND_TIERS:
                leading, why = _llm_leading(llm, q)
                if leading:
                    kill(q, "llm_leading", f"LLM 引导性闸：{why or '判定引导性过强'}")
                    continue
            kept.append(q)
        stage = kept

    # ③.7 软区间多样性择优（v2.6）：层超额时，优先裁掉与更早保留题相似度落在
    # [SOFT, HARD) 软区间的后来者。重复不做绝对禁止——配额宽裕时软区题照留；
    # 名额紧张时让位给更分散的题。实测三套已交付题库软区占比≈0，本闸是保险丝，
    # 防的是范氏这类强风格化题库（模板句式密集）在扩产时的相似度漂移。
    by_tier_soft = {}
    for q in stage:
        by_tier_soft.setdefault(q.get("tier"), []).append(q)
    removed_soft = set()
    for tier, items in by_tier_soft.items():
        want = quota.get(tier)
        if want is None or len(items) <= want:
            continue
        sims = []
        for i, q in enumerate(items):
            g = _grams(q.get("text"))
            best = max((_jaccard(g, _grams(prev.get("text"))) for prev in items[:i]),
                       default=0.0)
            sims.append((best, i, q))
        soft = sorted((t for t in sims if SOFT_DUP_THRESHOLD <= t[0] < DUP_THRESHOLD),
                      key=lambda t: (-t[0], -t[1]))  # 最相似且最晚者先让位
        for best, _, q in soft[:len(items) - want]:
            removed_soft.add(id(q))
            kill(q, "soft_duplicate_trim",
                 f"软区多样性：与更早题目最大相似度 {best:.2f} ∈ "
                 f"[{SOFT_DUP_THRESHOLD}, {DUP_THRESHOLD})，层超额时让位给更分散的题")
    stage = [q for q in stage if id(q) not in removed_soft]

    # ④ 配额裁剪。基座是画像覆盖均衡；给了配比轴（意图/赛道）时先按「超目标最多」
    #    缩小候选面，组内仍走画像均衡。多轴并存时按合计超额择优——两轴同时超标的
    #    题最先让位，只有一轴超标的次之，都达标则完全退回画像均衡，不为凑配比误伤。
    order = {id(q): i for i, q in enumerate(stage)}
    by_tier = {}
    for q in stage:
        by_tier.setdefault(q.get("tier"), []).append(q)
    removed = set()
    n_l13 = sum(int(quota.get(t) or 0) for t in NO_BRAND_TIERS)
    axes = []   # [(轴名, key_fn, targets, running_counts)]
    for label, mix, key_fn in (("意图组", intent_mix, intents.group_of),
                               ("赛道", track_mix, track_of)):
        if not mix:
            continue
        targets = mix_targets_for(mix, n_l13)
        if not targets:
            continue
        counts = Counter(key_fn(q) for q in stage if q.get("tier") in NO_BRAND_TIERS)
        axes.append((label, key_fn, targets, counts))

    for tier, items in by_tier.items():
        want = quota.get(tier)
        if want is None:
            continue
        pool = list(items)
        live = axes if tier in NO_BRAND_TIERS else []
        while len(pool) > want:
            cand, hot_note = list(pool), ""
            if live:
                def _sur(q):  # 该题在各轴上的超额合计（只计正超额）
                    return sum(max(0, cnt[fn(q)] - tg.get(fn(q), 0))
                               for _, fn, tg, cnt in live)
                best = max(_sur(q) for q in pool)
                if best > 0:
                    cand = [q for q in pool if _sur(q) == best]
                    hot_note = "；".join(
                        "{}「{}」超目标（{}/{}）".format(
                            lb, fn(cand[0]), cnt[fn(cand[0])], tg.get(fn(cand[0]), 0))
                        for lb, fn, tg, cnt in live
                        if cnt[fn(cand[0])] - tg.get(fn(cand[0]), 0) > 0)
            counts = Counter(str(q.get("persona") or "") for q in cand)
            maxc = max(counts.values())
            tied = [p for p, c in counts.items() if c == maxc]
            # 并列时删「最后一题出现最晚」的画像，保证确定性
            victim_p = max(tied, key=lambda p: max(
                order[id(q)] for q in cand if str(q.get("persona") or "") == p))
            victim = max((q for q in cand if str(q.get("persona") or "") == victim_p),
                         key=lambda q: order[id(q)])
            pool.remove(victim)
            removed.add(id(victim))
            for _, fn, _tg, cnt in live:
                cnt[fn(victim)] -= 1
            why = (hot_note + "，组内按画像「{}」均衡删最晚一题".format(victim_p)) if hot_note \
                else "画像「{}」层内占比最多，删其最晚出现的一题".format(victim_p)
            kill(victim, "quota_trim", f"配额裁剪：{tier} 超额（配额 {want}），" + why)

    kept = [q for q in stage if id(q) not in removed]
    return kept, log


GATE_LABELS = {
    "blacklist": "黑名单卖点词",
    "brand_word": "品牌词违规",
    "near_duplicate": "近重复",
    "soft_duplicate_trim": "软区多样性让位",
    "missing_source_concern": "L3缺source_concern",
    "llm_leading": "LLM引导性",
    "quota_trim": "配额裁剪",
}


def main(argv=None):
    """真跑：候选 + 调研 + 配置 → 机械闸 → 终库（id 重编 q001~）+ 汰选日志。

    用法：python3 -m geo.qbank <config.json> <questions_candidates.json>
    调研文件取 config["competitors_file"]；终库与汰选日志写到候选题库所在目录。"""
    import sys
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        raise SystemExit("用法：python3 -m geo.qbank <config.json> <questions_candidates.json>")
    root = Path(__file__).resolve().parents[1]
    cfg = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    research = json.loads((root / cfg["competitors_file"]).read_text(encoding="utf-8"))
    cand_path = Path(argv[1])
    candidates = load_bank(cand_path)
    quota = cfg["tier_quota"]
    brand_words = tuple(dict.fromkeys([cfg["brand"], *cfg.get("aliases", [])]))

    kept, log = prune(candidates, research, quota, brand_words=brand_words, llm=None)

    final = []
    for i, q in enumerate(kept, 1):
        item = {
            "id": f"q{i:03d}",
            "text": q["text"],
            "tier": q["tier"],
            "kind": "brand" if q["tier"] == "L4" else "category",
            "persona": q["persona"],
            "intent": q.get("intent", ""),
        }
        if q.get("source_concern"):
            item["source_concern"] = q["source_concern"]
        final.append(item)

    errs = validate_bank(final, quota, trait_blacklist(research), brand_words)
    if errs:
        raise SystemExit("终库未过 validate_bank：\n" + "\n".join(errs))

    out = cand_path.parent
    (out / "questions.json").write_text(
        json.dumps(final, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    stats = Counter(GATE_LABELS.get(e["gate"], e["gate"]) for e in log)
    payload = {
        "candidates": len(candidates),
        "kept": len(final),
        "removed_by_reason": dict(stats),
        "removed": log,
    }
    (out / "qbank_prune_log.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"qbank: {len(candidates)} 候选 → {len(final)} 题；"
          f"汰选 {len(log)} 条：{dict(stats)}")


if __name__ == "__main__":
    main()
