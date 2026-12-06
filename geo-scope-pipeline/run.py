#!/usr/bin/env python3
"""端到端编排：config → 多平台采集 → 评审 → 多视图聚合 → results.json → 报告。

用法: python3 run.py config/example.json
      （各平台密钥按 config 里的 api_key_env 从环境变量读取，代码和配置里不存密钥）
测试注入: pipeline(config, chat_fn=..., llm=...) 全程无真实网络。

要点：
- config["platforms"] 数组逐平台采集（collect.run 并发 + 断点续采）；
- 校验：questions 带 tier 时走 qbank.validate_bank，否则退回 research.validate_questions；
- rubric/评审走 config["judge_model"]（不联网）；judge 文件按 judge-<qid>-<tag>-<n>.json
  断点续评；config["judge_enabled"]=false 时整段跳过（不探针、不出 rubric、不打分），
  推荐值类指标留空，提及/位次/引用照常；
- 平台条目可带 samples（每题采几次），缺省用全局 samples_per_question；
- metrics 多视图：by_platform / weighted / by_tier / natural / by_intent_group / by_scene / by_persona；
- 产物：results.json、report.md、report.html（数据报告）、report_board.html（仪表盘）。
"""
import hashlib
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from geo import (aliases as aliases_mod, ark_client, blend, collect, intents,
                 llm_client,
                 judge, metrics, question_review, report, research, searches, source_candidates, sources)

try:
    from geo import qbank  # 可选：缺席时退回 research.validate_questions
except ImportError:
    qbank = None

try:
    from geo import report_html  # 可选：数据报告
except ImportError:
    report_html = None

try:
    from geo import report_board  # 可选：仪表盘报告
except ImportError:
    report_board = None

ROOT = Path(__file__).resolve().parent


# 评审降级链：rubric 与逐条打分只用一个裁判。「同尺同裁判」是方法论承诺——**不能中途换裁判**，
# 否则各主体的推荐值不同尺，横向对比失去意义。
# 做法：开跑前探针选定一个可用裁判，全程锁死；探针失败才顺链下移，并把实际
# 裁判写进 meta 供报告披露。
JUDGE_CHAIN = [
    {"tag": "ark", "provider": "ark"},                       # model 由 config.judge_model 决定
    {"tag": "glm", "provider": "zhipu", "model": "glm-4.5-air",
     "base_url": "https://open.bigmodel.cn/api/paas/v4", "api_key_env": "ZHIPU_API_KEY"},
    {"tag": "sf-deepseek", "provider": "openai_compat", "model": "deepseek-ai/DeepSeek-V4-Pro",
     "base_url": "https://api.siliconflow.cn/v1", "api_key_env": "SILICONFLOW_API_KEY"},
]


def _judge_llm(config, log=print):
    """选定唯一裁判并返回 (llm, 裁判标识)。探针一发即知，别跑到半路才发现密钥或余额有问题。"""
    want = config.get("judge_chain") or JUDGE_CHAIN
    last = None
    for cand in want:
        plat = dict(cand)
        if plat.get("provider") == "ark":
            plat["model"] = config["judge_model"]
        plat["web_search"] = False
        try:
            llm_client.chat(plat, [{"role": "user", "content": "回复OK"}],
                            timeout=60, retries=1)
        except Exception as e:
            last = e
            log("评审探针：{} 不可用（{}: {}），换下一家".format(
                plat.get("model"), type(e).__name__, str(e)[:90]))
            continue
        if plat.get("tag") != "ark":
            log("评审裁判降级为 {}——全程锁死这一家（同尺同裁判），报告将披露".format(plat["model"]))

        def llm(prompt, _p=plat):
            raw = llm_client.chat(_p, [{"role": "user", "content": prompt}],
                                  timeout=180, retries=2)
            return llm_client.normalize(raw, _p)["answer_text"]
        return llm, plat["model"]
    raise RuntimeError("评审降级链全不可用（最后一个错误：{}）——先检查密钥和账户余额再跑，"
                       "别让它跑到评审阶段才炸".format(last))


def _llm_via_ark(config):
    """向后兼容的旧入口（测试与外部调用方仍在用）。"""
    model = config["judge_model"]

    def llm(prompt):
        raw = ark_client.chat(model, [{"role": "user", "content": prompt}], web_search=False)
        return (raw.get("choices") or [{}])[0].get("message", {}).get("content", "")
    return llm


def _brand_maps(config, res):
    """竞品条目的 traits 字段（W6 卖点词表）在此忽略，只取 name/aliases。
    v2.5：全部别名过 aliases.expand 变体扩充（全半角/去空格/括号拆分/连字符）。"""
    brand = config["brand"]
    aliases = aliases_mod.expand(config.get("aliases", [brand]))
    all_brands = {brand: aliases}
    for c in res.get("competitors", []):
        name = c["name"] if isinstance(c, dict) else str(c)
        als = list(c.get("aliases", [])) if isinstance(c, dict) else []
        all_brands[name] = aliases_mod.expand(als or [name])
    return brand, aliases, all_brands


def _validate(questions, config, res, all_brands):
    """带 tier 且 qbank 在场 → validate_bank（黑名单=卖点词∪全体品牌词）；否则 v1 校验。"""
    if config.get("fixed_question_bank_file"):
        from geo import fixed_bank
        return fixed_bank.validate(questions, config, res, all_brands)
    has_tier = bool(questions) and all(
        isinstance(q, dict) and str(q.get("tier") or "").strip() for q in questions)
    if has_tier and qbank is not None:
        blacklist = set(qbank.trait_blacklist(res))
        for name, als in all_brands.items():
            blacklist.add(name)
            blacklist.update(als)
        return qbank.validate_bank(questions, config.get("tier_quota") or {}, blacklist)
    return research.validate_questions(
        questions, forbidden_in_category=config.get("aliases", []))


def pipeline(config, chat_fn=None, llm=None, raw_dir="data/raw", out_dir="data/out", log=print):
    res = research.load_research(ROOT / config["competitors_file"])
    questions = research.load_questions(ROOT / config["questions_file"])
    brand, aliases, all_brands = _brand_maps(config, res)
    errs = _validate(questions, config, res, all_brands)
    if errs:
        raise SystemExit("问题库校验失败: " + "; ".join(errs))
    # 人工题库审核必须早于裁判探针、平台探针及任何采集调用。
    reviewed = question_review.require_approval(config, res, questions, ROOT)
    raw_dir, out_dir = question_review.run_paths(config, res, questions, raw_dir, out_dir)
    platforms = config["platforms"]
    llm_injected = llm is not None  # 测试注入通道走顺序评审，保确定性
    # 推荐值评审可关：日常复测只看提及/首推时可以关掉，评审约占一次复测花费的三分之一。
    # 关掉后不探针裁判、不出 rubric、不逐条打分；scores 为空，avg_recommend 一律 None（未评≠0 分）。
    judge_on = bool(config.get("judge_enabled", True))
    judge_by = config["judge_model"] if judge_on else None
    if llm is None and judge_on:
        llm, judge_by = _judge_llm(config, log=log)
    raw_path, out_path = Path(raw_dir), Path(out_dir)

    # ①.0 采集前置探针：每家打一发最小请求，余额不足/密钥错误在此暴露。
    # 不少平台余额不足时返回的是**静默 403/402**，不探针就得跑到
    # 半路才发现，几十分钟与已花的钱一起打水漂。断点续采时跳过已满的平台。
    if chat_fn is None and config.get("preflight", True):
        dead = []
        for p_ in platforms:
            done_n = len(list((raw_path / p_["tag"]).glob("*.json"))) if (raw_path / p_["tag"]).is_dir() else 0
            if done_n >= len(questions) * collect.samples_for(config, p_):
                continue                      # 这家已采满，不必探
            try:
                llm_client.chat(dict(p_, web_search=False),
                                [{"role": "user", "content": "回复OK"}],
                                timeout=60, retries=1)
            except Exception as e:
                dead.append("{}（{}）：{}".format(p_.get("label") or p_["tag"],
                                                 p_.get("model"), str(e)[:110]))
        if dead:
            raise RuntimeError("采集前置探针未通过，以下平台现在打不通——"
                               "先处理再跑，避免半路炸掉：\n  · " + "\n  · ".join(dead))
        log("采集前置探针：{} 家平台全部可用".format(len(platforms)))

    # ① 双平台采集（并发 + 断点续采；单条双重失败落 error.json 不炸全场）
    records_by_tag = collect.run(config, questions, chat_fn=chat_fn, out_dir=raw_dir, log=log)
    if config.get("require_complete", False):
        from geo import fixed_bank
        fixed_bank.require_collection_complete(config, questions, records_by_tag)

    # ② rubric：judge_model 自建评分标准（一次，落盘）
    raw_path.mkdir(parents=True, exist_ok=True)
    rubric_file = raw_path / "rubric.json"
    if not judge_on:
        rubric = None
    elif rubric_file.exists():
        rubric = json.loads(rubric_file.read_text())["rubric"]
    else:
        # rubric 是全管线唯一"单点"LLM 调用（一次断连会拖垮整单）——独立重试
        last = None
        for att in range(3):
            try:
                rubric_text = llm(judge.build_rubric_prompt())
                break
            except Exception as e:
                last = e
                log(f"rubric 生成失败（{type(e).__name__}），重试 {att + 1}/3")
                import time as _t
                _t.sleep(3 * (att + 1))
        else:
            raise RuntimeError(f"rubric 生成三试皆败: {last}")
        rubric = judge.parse_rubric(rubric_text)
        rubric_file.write_text(json.dumps(
            {"rubric": rubric, "raw_text": rubric_text}, ensure_ascii=False, indent=1))
    if judge_on:
        rubric_out = dict(rubric)
        rubric_out.setdefault("generated_by", judge_by)   # 实际裁判（可能已降级），报告据此披露
        rubric_out["rubric_raw_file"] = str(raw_path / "rubric.json")
    else:
        rubric_out = {"disabled": True, "generated_by": None,
                      "note": "本次未做推荐值评审（judge_enabled=false）：推荐值留空，提及、位次、引用照常统计"}

    # ③ 响应记录：逐平台 提及/位次/引用；id = <qid>-<tag>-<n>
    responses = []
    for p in platforms:
        tag = p["tag"]
        for rec in records_by_tag.get(tag, []):
            norm = rec["normalized"]
            mr = metrics.mention_and_rank(norm["answer_text"], aliases, all_brands)
            responses.append({
                "id": f"{rec['question_id']}-{tag}-{rec['sample_no']}",
                "question_id": rec["question_id"],
                "platform_tag": tag,
                "raw_file": f"{raw_dir}/{tag}/{rec['question_id']}-{rec['sample_no']}.json",
                "answer_text": norm["answer_text"],
                "mentioned": mr["mentioned"],
                "position": mr["position"],
                "brand_order": mr["brand_order"],
                "citations": norm["citations"],
                "search_candidates": source_candidates.from_provider(rec.get("provider_response"), norm),
                "search_queries": [c["query"] for c in
                                   searches.extract_calls(rec.get("provider_response"))],
            })

    # ④/④b 推荐值评审（v2.4 并行化：单条评审相互独立，强品牌下评审量远大于采集量，
    # 串行是全管线最长一段——线程池并发 judge_workers 路；断点续评/单条落证据语义不变；
    # 测试注入 llm 时保持顺序执行，聚合一律按任务原序装配保输出确定性）
    tasks = []  # (subject, response, judge_file)
    for r in responses if judge_on else []:
        if r["mentioned"]:
            tasks.append((brand, r, raw_path / f"judge-{r['id']}.json"))
    for name in all_brands if judge_on else []:
        if name == brand:
            continue
        for r in responses:
            if name in r["brand_order"]:
                tasks.append((name, r, raw_path / f"judge-{name}-{r['id']}.json"))

    jlock = threading.Lock()

    def _do_judge(item):
        subj, r, jf = item
        try:
            s = judge.score_response(llm, rubric, r["answer_text"], subj)
        except Exception as e:  # 单条评审失败：落证据继续，绝不炸整批
            (jf.parent / (jf.stem + ".error.json")).write_text(json.dumps(
                {"response_id": r["id"], "subject": subj,
                 "error": f"{type(e).__name__}: {e}"[:600]}, ensure_ascii=False, indent=1))
            with jlock:
                log(f"judge[{subj}] FAIL {r['id']}: {type(e).__name__}")
            return
        payload = {"score": s, "response_id": r["id"]}
        if subj != brand:
            payload["subject"] = subj
        jf.write_text(json.dumps(payload, ensure_ascii=False, indent=1))
        with jlock:
            log(f"judge[{subj}] {r['id']}: {s['recommend_value']}")

    pending = [t for t in tasks if not t[2].exists()]
    if pending:
        if llm_injected:
            for t in pending:
                _do_judge(t)
        else:
            jw = max(1, int(config.get("judge_workers", config.get("collect_workers", 24))))
            with ThreadPoolExecutor(max_workers=jw) as ex:
                list(ex.map(_do_judge, pending))

    if config.get("require_complete", False) and judge_on:
        from geo import fixed_bank
        fixed_bank.require_judging_complete(tasks)

    scores, competitor_scores = [], []
    for subj, r, jf in tasks:
        if not jf.exists():  # 评审失败条目：error.json 已留证据
            continue
        s = json.loads(jf.read_text())["score"]
        entry = {"response_id": r["id"], "platform_tag": r["platform_tag"], "subject": subj,
                 "recommend_value": s["recommend_value"],
                 "evidence_quote": s["evidence_quote"], "judge_raw_file": str(jf)}
        (scores if subj == brand else competitor_scores).append(entry)

    scores_by_subject = {brand: scores}
    for e in competitor_scores:
        scores_by_subject.setdefault(e["subject"], []).append(e)

    # ⑤ 聚合三视图：分平台 → 权重合成 → 分层（全部主体=品牌+竞品，推荐值按主体隔离）
    by_platform = {}
    for p in platforms:
        tag = p["tag"]
        plat_rs = [r for r in responses if r["platform_tag"] == tag]
        subj = {brand: metrics.aggregate(plat_rs, scores, aliases)}
        for name in all_brands:
            if name != brand:
                subj[name] = metrics.aggregate(
                    plat_rs, scores_by_subject.get(name, []), all_brands[name])
        by_platform[tag] = subj
    weighted = blend.combine(by_platform, platforms)
    tiered = blend.by_tier(questions, responses, scores_by_subject, all_brands, platforms)
    natural = blend.natural(questions, responses, scores_by_subject, all_brands, platforms,
                            tier_weights=config.get("natural_tier_weights"))

    # v2.2 意图分组视图（自然口径：L4 点名题不参与，露出恒真同理由剔除）
    by_intent_group = blend.by_bucket(
        questions, responses, scores_by_subject, all_brands, platforms,
        lambda q: None if str(q.get("tier") or "").strip() == "L4" else intents.group_of(q))

    # v3.8 场景视图（会议主轴）：指标按决策场景独立聚合。
    # 为什么必须独立聚合——混在一起的总榜会让品牌拿着错误的对手去优化：
    # 某个场景的头号对手，换到另一个场景可能连前五都进不去。
    # 同样剔 L4（点名题露出恒真，不反映自然心智）。
    # qbank 按契约「允许缺席」，桩模块也可能只实现一部分——逐属性取，别假设它完整
    _track_of = getattr(qbank, "track_of", None) or (
        lambda q: str((q or {}).get("track") or "").strip() or "未分类")
    by_scene = blend.by_bucket(
        questions, responses, scores_by_subject, all_brands, platforms,
        lambda q: None if str(q.get("tier") or "").strip() == "L4" else _track_of(q))

    # v4.0 画像视图：同一批题按「谁在问」切开。qbank 早就强制 persona 非空
    # （qbank.py 的 L3 校验要求逐字溯源到画像 concerns），数据一直在，只是从没聚合过。
    # 它回答的是场景/意图都回答不了的问题——**哪一类人找不到你**。
    # 场景讲「什么事」，画像讲「谁」，同一道题两个维度独立，不能互相推断。
    by_persona = blend.by_bucket(
        questions, responses, scores_by_subject, all_brands, platforms,
        lambda q: None if str(q.get("tier") or "").strip() == "L4"
        else (str(q.get("persona") or "").strip() or None))

    # v2.2 四态结局分布（自然口径 + L4 点名口径分开算，主体隔离同 aggregate）
    tier_by_qid = {q["id"]: str(q.get("tier") or "").strip()
                   for q in questions if isinstance(q, dict) and q.get("id")}
    nat_rs = [r for r in responses if tier_by_qid.get(r["question_id"]) not in ("", "L4")]
    l4_rs = [r for r in responses if tier_by_qid.get(r["question_id"]) == "L4"]
    outcomes = {"threshold": metrics.RECOMMEND_THRESHOLD, "natural": {}, "l4": {}}
    for name in all_brands:
        als = list(all_brands[name] or []) + [name]
        sc = scores_by_subject.get(name, [])
        if nat_rs:
            outcomes["natural"][name] = metrics.outcome_dist(nat_rs, sc, als)
        if l4_rs:
            outcomes["l4"][name] = metrics.outcome_dist(l4_rs, sc, als)

    # v2.2 检索行为：豆包实际发起的 web_search 检索词（离线重算自 provider_response）
    search_behavior = searches.analyze(records_by_tag, questions, all_brands, platforms)

    # 重跑不吞人工成果：印象归纳/自由发挥区若已回填，原样带过来
    prev_imp, prev_extras = {"positive": [], "negative": []}, ""
    prev_file = out_path / "results.json"
    if prev_file.exists():
        try:
            prev = json.loads(prev_file.read_text())
            if prev.get("impressions", {}).get("positive") or prev.get("impressions", {}).get("negative"):
                prev_imp = prev["impressions"]
            prev_extras = prev.get("extras_freeform", "") or ""
        except Exception:
            pass

    all_citations = [c for r in responses for c in r["citations"]]
    all_records = [r for recs in records_by_tag.values() for r in recs]
    results = {
        "meta": {
            "brand": brand, "aliases": aliases,
            "industry": config.get("industry", ""),
            "platforms": [{"tag": p["tag"], "label": p.get("label", p["tag"]),
                           "model": p["model"], "weight": p.get("weight"),
                           "web_search": p.get("web_search", True),
                           "samples": collect.samples_for(config, p)}
                          for p in platforms],
            "judge_enabled": judge_on,
            "require_complete": config.get("require_complete", False),
            "fixed_question_bank_file": config.get("fixed_question_bank_file"),
            "question_source": config.get("question_source"),
            "question_review": reviewed,
            "collected_start": min((r["ts"] for r in all_records), default=""),
            "collected_end": max((r["ts"] for r in all_records), default=""),
            "n_questions": len(questions), "n_calls": len(all_records),
            "generator": "geo-scope",
            # 出品方署名（name/small/tagline/logo/product_board），不传则用默认署名 GEO-Scope
            "issuer": config.get("issuer"),
            # v2.2 题库版本冻结：内容哈希，复测差分的可比性前提（同版本=逐字同题库）
            "qbank_version": hashlib.sha256(json.dumps(
                questions, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12],
            "intent_group_rules": intents.rules_manifest(),
            # 披露事项（如竞品同门关系），随 config 透传进报告，保叙事诚实
            "brand_notes": config.get("brand_notes", []),
        },
        "questions": questions,
        "competitors": [n for n in all_brands if n != brand],
        "responses": responses,
        "rubric": rubric_out,
        "scores": scores,
        "competitor_scores": competitor_scores,
        "metrics": {"by_platform": by_platform, "weighted": weighted,
                    "by_tier": tiered, "natural": natural,
                    "by_intent_group": by_intent_group, "by_scene": by_scene,
                    "by_persona": by_persona, "outcomes": outcomes},
        "sources": {"clusters": sources.cluster(all_citations),
                    "total_citations": len(all_citations)},
        "search_behavior": search_behavior,
        "impressions": prev_imp,  # 人工归纳成果重跑保留；首跑为空，可人工回填
        "extras_freeform": prev_extras,
    }
    out_path.mkdir(parents=True, exist_ok=True)
    (out_path / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1))
    (out_path / "report.md").write_text(report.render(results))
    artifacts = "results.json + report.md"
    if report_html is not None:
        (out_path / "report.html").write_text(report_html.render_html(results))
        artifacts += " + report.html"
    if report_board is not None:
        (out_path / "report_board.html").write_text(report_board.render(results))
        artifacts += " + report_board.html"
    log(f"done: {out_path}/{artifacts} | "
        f"加权露出率={weighted.get(brand, {}).get('exposure_rate')}")
    return results


if __name__ == "__main__":
    cfg = json.loads(Path(sys.argv[1] if len(sys.argv) > 1 else "config/example.json").read_text())
    # raw/out 目录可由 config 指定（多个项目并行互不踩踏）
    pipeline(cfg,
             raw_dir=cfg.get("raw_dir", "data/raw"),
             out_dir=cfg.get("out_dir", "data/out"))
