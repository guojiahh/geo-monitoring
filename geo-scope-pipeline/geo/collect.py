"""采集编排 v2：问题集 × 多平台 → 并发真实调用 → data/raw/<平台tag>/ 原始落盘。

契约：
- config["platforms"] 为数组 [{tag,label,model,weight,web_search}]，每平台独立采一遍；
- 每题采样次数：平台条目的 samples 优先，否则全局 samples_per_question（默认 1），见 samples_for；
- 每平台子目录 <out_dir>/<tag>/qNNN-<n>.json，校验题面、生成配置及最终答复质量后复用；
- record 结构同 v1，另加 "platform_tag" 字段；
- 并发：stdlib ThreadPoolExecutor，并发度 config["collect_workers"]（默认 24），
  任务粒度=单次调用（跨平台混排无妨）；log 用一把 threading.Lock 保线程安全；
- 单条调用保留供应商既有传输/搜索预算；collect_attempts=2 显式启用最多一次整题补采。
  各平台首轮完成后仅补失败格；RETRY/FAIL/FATAL 日志供监督器区分处理；
- chat_fn 注入（测试/回放）时不并发，顺序执行保确定性。
落盘记录绝不包含密钥；provider_response 原样保存，normalize 结果并存。
"""
import hashlib
import json
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from pathlib import Path

from . import ark_client, llm_client, response_quality, source_candidates, collection_retry, collection_scheduler

CST = timezone(timedelta(hours=8))


def _now():
    return datetime.now(CST).isoformat(timespec="seconds")


def samples_for(config, platform):
    """该平台每题采几次：平台条目的 samples 优先，否则全局 samples_per_question（默认 1）。

    按平台定采样次数：随机性集中在个别平台时（例如日测里豆包一家占了日间方差的绝大部分），
    只给那一家多采几次取平均，其余平台照旧 1 次——降噪效果相近，成本只加那一家。"""
    return max(1, int(platform.get("samples") or config.get("samples_per_question", 1)))


def collect_one(question, platform, chat_fn=None, sample_no=1):
    """单平台单问采集，返回 record dict。失败抛异常由上层决定记录/跳过。

    v2.7 多模型商：无注入时按 platform["provider"] 路由（ark 默认/openai_compat/zhipu）；
    chat_fn 注入通道保持 v1 签名与 ark 形状（测试/回放不受 provider 影响）。"""
    model = platform["model"]
    messages = [{"role": "user", "content": question["text"]}]
    if chat_fn is not None:
        raw = chat_fn(model, messages, web_search=platform.get("web_search", True))
        norm = ark_client.normalize(raw)
    else:
        raw = llm_client.chat(platform, messages)
        norm = llm_client.normalize(raw, platform)
    norm['search_candidates'] = source_candidates.from_provider(raw, norm)
    record = {
        "question_id": question["id"],
        "sample_no": sample_no,
        "platform_tag": platform["tag"],
        "ts": _now(),
        "model": model,
        "request_digest": hashlib.sha256(
            json.dumps(messages, ensure_ascii=False).encode()).hexdigest()[:16],
        "collection_signature": response_quality.collection_signature(platform),
        "answer_quality_version": response_quality.QUALITY_VERSION,
        "provider_response": raw,
        "normalized": norm,
    }
    issues = response_quality.validate_record(record, platform)
    if issues:
        raise response_quality.AnswerQualityError(issues, record=record)
    return record


def run(config, questions, chat_fn=None, out_dir="data/raw", log=print):
    """全平台全量采集，返回 {tag: [records]}（每平台内按题序×采样序稳定排列）。

    - 断点续采：已有记录必须通过身份、生成配置签名和答复质量校验；
      不兼容或不合格的旧缓存保持原文件，要求另建批次，不静默覆盖；
    - 双重失败（ark_client 内部重试后仍抛）写 <qid>-<n>.error.json 并继续，
      该条不进返回值；下轮 run 会自动重试（主文件不存在即重采）；
    - 成功后顺手清掉同名残留 error 文件。
    """
    attempts, retry_delay = collection_retry.policy(config)
    retry_enabled = attempts > 1
    out = Path(out_dir)
    platforms = config["platforms"]
    if len({p["tag"] for p in platforms}) != len(platforms):
        raise ValueError("Duplicate platform tags would overwrite response slots")
    if len({q["id"] for q in questions}) != len(questions):
        raise ValueError("Duplicate question IDs would overwrite response slots")
    adaptive_plans = collection_scheduler.plans(config, platforms)
    managed_mode = retry_enabled or adaptive_plans is not None
    Outcome = collection_scheduler.TaskOutcome
    n_by_tag = {p["tag"]: samples_for(config, p) for p in platforms}
    max_samples = max(n_by_tag.values(), default=1)

    lock = threading.Lock()

    def tlog(msg):
        with lock:
            log(msg)

    # 任务粒度 = 单次调用；slots 预分配保证返回顺序与线程完成顺序无关。
    # v3.2 交错排队：按题为主序、平台为内序——平台优先排队会让全部工人先集体
    # 磨最慢的联网平台（GLM 段独占线程池），快平台干等；交错后快慢平台同时推进。
    slots = {p["tag"]: [None] * (len(questions) * n_by_tag[p["tag"]]) for p in platforms}
    idx_by_tag = {p["tag"]: 0 for p in platforms}
    tasks = []  # (platform, question, sample_no, path, slot_idx)
    for p in platforms:
        (out / p["tag"]).mkdir(parents=True, exist_ok=True)
    for q in questions:
        for s in range(1, max_samples + 1):
            for p in platforms:
                tag = p["tag"]
                if s > n_by_tag[tag]:
                    continue
                tasks.append((p, q, s, out / tag / f"{q['id']}-{s}.json", idx_by_tag[tag]))
                idx_by_tag[tag] += 1

    attempt_evidence = {}

    def do(task, attempt=1):
        p, q, s, path, idx = task
        tag = p["tag"]
        err_path = path.parent / (path.stem + ".error.json")

        def fail(exc, cached_path=None, level="FAIL", decision=None):
            # Keep each failed attempt separately. The small .error file is only
            # the latest pointer, not a substitute for the raw rejected evidence.
            evidence = {
                "question_id": q["id"], "sample_no": s, "platform_tag": tag,
                "ts": _now(), "error": f"{type(exc).__name__}: {exc}",
                "answer_quality": getattr(exc, "answer_quality", None),
                "collection_attempt": attempt, "max_collection_attempts": attempts,
                "failure_class": decision.reason if decision else "invalid_existing_cache",
                "retryable": decision.retryable if decision else False,
            }
            if cached_path:
                evidence["preserved_cache"] = str(cached_path)
            for key in ("record", "provider_response", "partial_events", "diagnostics", "attempt_history", "collection_evidence"):
                value = getattr(exc, key, None)
                if value is not None:
                    evidence[key] = value
            diagnostic_dir = out / "diagnostics" / tag / path.stem
            diagnostic_dir.mkdir(parents=True, exist_ok=True)
            evidence_path = diagnostic_dir / (datetime.now(CST).strftime("%Y%m%d-%H%M%S-%f")
                                               + "-" + uuid.uuid4().hex[:8] + ".json")
            serialized = json.dumps(evidence, ensure_ascii=False, indent=1)
            # Failed tool loops can contain another provider's diagnostics.
            # Redact all configured provider keys, not only this platform's key.
            key_names = {item.get("api_key_env") or "ARK_API_KEY" for item in platforms}
            key_names.update(k for k in os.environ if k.endswith(("_API_KEY", "_SECRET", "_TOKEN")))
            secrets = [os.environ[k] for k in key_names if os.environ.get(k)]
            for secret in sorted(secrets, key=len, reverse=True):
                serialized = serialized.replace(secret, "[REDACTED]")
            evidence_path.write_text(serialized)
            latest = {k: evidence[k] for k in ("question_id", "sample_no", "platform_tag", "ts", "error", "answer_quality")}
            latest.update(collection_attempt=attempt, max_collection_attempts=attempts,
                          failure_class=evidence["failure_class"], retryable=evidence["retryable"],
                          state=level.lower())
            latest["evidence_file"] = str(evidence_path)
            attempt_evidence.setdefault(str(path), []).append(str(evidence_path))
            summary = json.dumps(latest, ensure_ascii=False, indent=1)
            safe_error = str(exc)
            for secret in sorted(secrets, key=len, reverse=True):
                summary = summary.replace(secret, "[REDACTED]")
                safe_error = safe_error.replace(secret, "[REDACTED]")
            err_path.write_text(summary)
            tlog(f"{level} {tag}/{path.name}: attempt={attempt}/{attempts} "
                 f"{evidence['failure_class']}: {type(exc).__name__}: {safe_error}")

        if path.exists():
            # 只看文件在不在会串数据：raw 名字只带问题 ID（q001-1.json），而失败续跑
            # 会重出题库——新的 q001 是另一道题，旧文件却照样被当成它的答案读进来。
            # 余额不足中断后「补足→续跑」正是最常走的路径，这条静默串数据必须堵死。
            # request_digest 是题面的 sha256；配置签名进一步锁定思考/搜索预算。
            try:
                cached = json.loads(path.read_text())
            except (OSError, json.JSONDecodeError):
                cached = None
            cache_issues = []
            if cached is not None and isinstance(cached, dict):
                want = hashlib.sha256(json.dumps(
                    [{"role": "user", "content": q["text"]}],
                    ensure_ascii=False).encode()).hexdigest()[:16]
                got = cached.get("request_digest")
                if got != want or cached.get("model") != p["model"]:
                    cache_issues.append("question_or_model_mismatch")
                if (cached.get("question_id") != q["id"] or type(cached.get("sample_no")) is not int
                        or cached.get("sample_no") != s or cached.get("platform_tag") != tag):
                    cache_issues.append("record_identity_mismatch")
                signature = cached.get("collection_signature")
                want_signature = response_quality.collection_signature(p)
                if signature != want_signature:
                    # Opt-in migration still checks text/model/quality. It cannot
                    # override a present but incompatible generation signature.
                    if not (signature is None and config.get("allow_legacy_cache") is True):
                        cache_issues.append("missing_or_incompatible_collection_signature")
                cache_issues.extend(response_quality.validate_record(cached, p))
                if not cache_issues:
                    slots[tag][idx] = cached
                    tlog(f"skip(已存在) {tag}/{path.name}")
                    return Outcome()
            else:
                cache_issues.append("unreadable_cache")
            # A prior batch may already have been delivered. Never replace it
            # silently or spend on another call in the same occupied record slot.
            exc = response_quality.AnswerQualityError(cache_issues)
            exc.args = (str(exc) + "；原缓存保留，请为新配置/补采使用独立批次目录",)
            fail(exc, cached_path=path, level="FATAL" if managed_mode else "FAIL")
            return Outcome(fatal=managed_mode)
        try:
            rec = collect_one(q, p, chat_fn=chat_fn, sample_no=s)
        except Exception as e:
            decision = collection_retry.classify(e)
            will_retry = decision.retryable and attempt < attempts
            level = "RETRY" if will_retry else ("FATAL" if managed_mode and not decision.retryable else "FAIL")
            fail(e, level=level, decision=decision)
            return Outcome(needs_retry=will_retry, reduce_concurrency=decision.retryable, fatal=level == "FATAL")
        if retry_enabled:
            rec["collection_attempt"] = {"attempt": attempt, "max_attempts": attempts,
                                         "failed_attempt_evidence": attempt_evidence.get(str(path), [])}
        temp = path.with_name(path.name + "." + uuid.uuid4().hex[:8] + ".tmp")
        try:
            temp.write_text(json.dumps(rec, ensure_ascii=False, indent=1))
            # Exclusive atomic promotion: another invocation cannot overwrite an
            # already selected answer, even if it races after the initial check.
            os.link(temp, path)
        except OSError as exc:
            fail(exc, level="FATAL" if managed_mode else "FAIL",
                 decision=collection_retry.RetryDecision(False, "response_persistence_error"))
            return Outcome(fatal=managed_mode)
        finally:
            temp.unlink(missing_ok=True)
        if err_path.exists():  # 上轮失败本轮成功：清残留错误档
            err_path.unlink()
        slots[tag][idx] = rec
        n_cit = len(source_candidates.from_response(rec["normalized"]))
        tlog(f"collect {tag}/{path.name}: "
             f"{len(rec['normalized']['answer_text'])}字 {n_cit}搜索候选/来源")
        return Outcome(new_success=True)

    def run_wave(selected, workers=None):
        # Finish untouched cells before retrying failed cells. The coordinator
        # (not a provider worker) waits between waves, so backoff does not occupy
        # worker capacity and a slow platform cannot block another platform.
        if workers is None:
            pending = [task for task in selected if do(task).needs_retry]
            if pending:
                time.sleep(retry_delay)
                for task in pending:
                    do(task, attempt=2)
            return
        with ThreadPoolExecutor(max_workers=workers) as pool:
            outcomes = list(pool.map(do, selected))
            pending = [task for task, result in zip(selected, outcomes) if result.needs_retry]
            if pending:
                time.sleep(retry_delay)
                list(pool.map(lambda task: do(task, attempt=2), pending))

    if chat_fn is not None:  # 注入通道：顺序执行，保测试确定性
        run_wave(tasks)
    else:
        # 独立平台池防止受账号限速的平台占满全局工人，让其他厂商也停摆。
        separate = config.get("collect_workers_by_platform")
        if separate:
            def platform_batch(platform):
                workers = max(1, int(separate.get(platform['tag'], 1)))
                selected = [t for t in tasks if t[0]['tag'] == platform['tag']]
                if adaptive_plans is None:
                    run_wave(selected, workers)
                    return
                tag = platform['tag']
                controller = collection_scheduler.Controller(adaptive_plans[tag])
                def schedule_event(value):
                    tlog(f"SCHEDULE {tag}: " + json.dumps(value, ensure_ascii=False, sort_keys=True))
                outcomes = collection_scheduler.run_wave(selected, do, controller, event=schedule_event)
                pending = [task for task, result in outcomes if result.needs_retry]
                if pending and not controller.halted:
                    time.sleep(retry_delay)
                    collection_scheduler.run_wave(pending, lambda task: do(task, attempt=2),
                                                  controller, event=schedule_event)
            with ThreadPoolExecutor(max_workers=max(1, len(platforms))) as pool:
                list(pool.map(platform_batch, platforms))
        else:
            workers = max(1, int(config.get("collect_workers", 24)))
            run_wave(tasks, workers)

    return {tag: [r for r in lst if r is not None] for tag, lst in slots.items()}
