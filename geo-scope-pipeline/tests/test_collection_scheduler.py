"""No-network adaptive window tests, including full 38 × 6 collection."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import copy
import json
from threading import Event, Lock, Barrier
import time

import pytest

from geo import collect, collection_scheduler as scheduler


def plan(initial=8, maximum=16, cooldown=2):
    return scheduler.AdaptivePlan(initial=initial, maximum=maximum, minimum=2,
        increase_after_successes=4, increase_step=2, cooldown_seconds=cooldown)


def test_controller_grows_only_new_successes_and_halves_on_failures():
    now = [0.0]
    c = scheduler.Controller(plan(), clock=lambda: now[0])
    for _ in range(50):
        assert c.observe(scheduler.TaskOutcome()) is None  # cached cells
    assert c.window == 8
    for _ in range(4):
        c.observe(scheduler.TaskOutcome(new_success=True))
    assert c.window == 10
    for _ in range(100):
        c.observe(scheduler.TaskOutcome(new_success=True))
    assert c.window == 16
    c.observe(scheduler.TaskOutcome(needs_retry=True, reduce_concurrency=True))
    assert c.window == 8 and c.cooling() == 2
    for _ in range(50):
        c.observe(scheduler.TaskOutcome(new_success=True))
    assert c.window == 8 and c.successes == 0  # successes during cooldown ignored
    c.observe(scheduler.TaskOutcome(reduce_concurrency=True))
    c.observe(scheduler.TaskOutcome(reduce_concurrency=True))
    c.observe(scheduler.TaskOutcome(reduce_concurrency=True))
    assert c.window == 2
    now[0] += 2
    for _ in range(4):
        c.observe(scheduler.TaskOutcome(new_success=True))
    assert c.window == 4


def test_sliding_window_does_not_enqueue_all_tasks():
    c = scheduler.Controller(plan(initial=2, maximum=8, cooldown=0))
    release, entered = Event(), Event()
    lock, calls, active = Lock(), [], [0]
    def worker(task):
        with lock:
            calls.append(task)
            active[0] += 1
            if active[0] == 2:
                entered.set()
        assert release.wait(3)
        with lock:
            active[0] -= 1
        return scheduler.TaskOutcome(new_success=True)
    events = []
    with ThreadPoolExecutor(max_workers=1) as runner:
        future = runner.submit(scheduler.run_wave, list(range(20)), worker, c, events.append)
        try:
            assert entered.wait(2)
            time.sleep(.02)
            assert calls == [0, 1]  # only current window submitted
        finally:
            release.set()
        result = future.result(timeout=3)
    assert [task for task, _ in result] == list(range(20))
    assert events[-1]['peak_inflight'] <= 8
    assert any(e['event'] == 'increase' for e in events)


def test_cooldown_delays_new_submissions_not_existing_completions():
    c = scheduler.Controller(plan(initial=2, maximum=4, cooldown=.04))
    times, lock = {}, Lock()
    def worker(task):
        with lock:
            times[task] = time.monotonic()
        if task == 0:
            return scheduler.TaskOutcome(needs_retry=True, reduce_concurrency=True)
        time.sleep(.005)
        return scheduler.TaskOutcome(new_success=True)
    scheduler.run_wave(range(5), worker, c)
    assert min(times[t] for t in [2, 3, 4]) - times[0] >= .03


def adaptive_config(tags=('ark', 'deepseek', 'qwen', 'ernie', 'yuanbao', 'kimi')):
    return {
        'platforms': [{'tag': tag, 'model': f'{tag}-unchanged'} for tag in tags],
        'samples_per_question': 1, 'collect_attempts': 2, 'collect_retry_backoff_seconds': 0,
        'collect_workers_by_platform': {tag: 6 if tag == 'kimi' else 16 for tag in tags},
        'collect_adaptive': {'enabled': True,
            'initial_workers_by_platform': {tag: 6 if tag == 'kimi' else 8 for tag in tags},
            'min_workers': 2, 'increase_after_successes': 4, 'increase_step': 2,
            'cooldown_seconds': .01},
    }


def test_228_unique_cells_parallel_growth_backoff_one_retry_and_cache_reuse(tmp_path, monkeypatch):
    cfg = adaptive_config()
    qs = [{'id': f'P{i}', 'text': f'固定原题{i}'} for i in range(1, 39)]
    original = collect.collect_one
    calls, active, peak, completed = Counter(), Counter(), Counter(), set()
    lock, all_platforms = Lock(), Barrier(6)
    logs = []
    def no_api(*args, **kwargs):
        raise AssertionError('No live API allowed')
    monkeypatch.setattr(collect.llm_client, 'chat', no_api)
    monkeypatch.setattr(collect.ark_client, 'chat', no_api)
    def local(q, p, chat_fn=None, sample_no=1):
        identity = (p['tag'], q['id'], sample_no)
        with lock:
            calls[identity] += 1
            attempt = calls[identity]
            active[p['tag']] += 1
            peak[p['tag']] = max(peak[p['tag']], active[p['tag']])
        try:
            if q['id'] == 'P1' and attempt == 1:
                all_platforms.wait(timeout=3)  # prove all six pools overlap
            if identity == ('deepseek', 'P2', 1):
                if attempt == 1:
                    raise RuntimeError('HTTP 429: temporary rate limit')
                with lock:
                    assert all(('deepseek', f'P{i}', 1) in completed for i in range(1, 39) if i != 2)
            time.sleep(.004)  # enough overlap to exercise actual growing windows
            result = original(q, p, chat_fn=lambda *a, **kw: {
                'choices': [{'message': {'content': '公开证据不足，暂不推荐这家品牌。'}, 'finish_reason': 'stop'}]
            }, sample_no=sample_no)
            with lock:
                completed.add(identity)
            return result
        finally:
            with lock:
                active[p['tag']] -= 1
    monkeypatch.setattr(collect, 'collect_one', local)
    result = collect.run(cfg, qs, out_dir=tmp_path, log=logs.append)
    assert len(calls) == len(completed) == 228
    assert sum(calls.values()) == 229
    assert calls[('deepseek', 'P2', 1)] == 2
    assert all(count == 1 for key, count in calls.items() if key != ('deepseek', 'P2', 1))
    assert all(len(rows) == 38 for rows in result.values())
    assert all(r['normalized']['answer_text'] == '公开证据不足，暂不推荐这家品牌。'
               for rows in result.values() for r in rows)
    schedules = [(line.split()[1][:-1], json.loads(line.split(': ', 1)[1]))
                 for line in logs if line.startswith('SCHEDULE ')]
    assert any(tag == 'deepseek' and e['event'] == 'decrease' for tag, e in schedules)
    assert any(tag == 'ark' and e['event'] == 'increase' for tag, e in schedules)
    assert not any(tag != 'deepseek' and e['event'] == 'decrease' for tag, e in schedules)
    assert all(peak[tag] <= cfg['collect_workers_by_platform'][tag] for tag in peak)
    assert all(e.get('peak_inflight', 0) <= cfg['collect_workers_by_platform'][tag] for tag, e in schedules)
    assert peak['kimi'] <= 6
    hashes = {p: p.read_bytes() for p in tmp_path.glob('*/*.json')}
    monkeypatch.setattr(collect, 'collect_one', no_api)
    cached_logs = []
    assert collect.run(cfg, qs, out_dir=tmp_path, log=cached_logs.append) == result
    assert all(p.read_bytes() == b for p, b in hashes.items())
    assert not any('"event": "increase"' in line for line in cached_logs)


def test_fatal_stops_new_submissions_without_waiting_for_exhaustion():
    c = scheduler.Controller(plan(initial=2, maximum=8, cooldown=0))
    calls = []
    def worker(task):
        calls.append(task)
        return scheduler.TaskOutcome(fatal=task == 0, new_success=task != 0)
    scheduler.run_wave(range(30), worker, c)
    assert set(calls) <= {0, 1}
    assert c.halted


@pytest.mark.parametrize('mutate', [
    lambda c: c['collect_adaptive'].update(enabled='true'),
    lambda c: c['collect_adaptive'].update(min_workers=True),
    lambda c: c['collect_adaptive'].update(cooldown_seconds=float('inf')),
    lambda c: c['collect_adaptive']['initial_workers_by_platform'].update(ark=17),
    lambda c: c['collect_workers_by_platform'].pop('kimi'),
])
def test_invalid_adaptive_config_fails_before_network(mutate):
    cfg = adaptive_config()
    mutate(cfg)
    with pytest.raises(ValueError):
        scheduler.plans(cfg, cfg['platforms'])
