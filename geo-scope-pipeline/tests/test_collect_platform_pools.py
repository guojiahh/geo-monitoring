"""独立平台线程池的离线集成检查，真实落盘/缓存，模型接口为本地桩。"""
from collections import Counter
from threading import Event, Lock

import pytest

from geo import collect


@pytest.fixture(autouse=True)
def forbid_real_api(monkeypatch):
    def reject(*args, **kwargs):
        raise AssertionError("离线线程池测试不得访问模型 API")

    monkeypatch.setattr(collect.llm_client, "chat", reject)
    monkeypatch.setattr(collect.ark_client, "chat", reject)


def fake_chat(model, messages, web_search=True):
    return {"choices": [{"message": {"content": model + " 回答 " + messages[0]["content"]}}]}


def fixtures():
    questions = [{"id": f"q{i}", "text": f"问题{i}"} for i in range(1, 5)]
    cfg = {"platforms": [
        {"tag": "slow", "model": "slow", "samples": 1},
        {"tag": "fast", "model": "fast", "samples": 1},
        {"tag": "default", "model": "default", "samples": 2},
    ], "samples_per_question": 1, "collect_workers": 1,
        "collect_workers_by_platform": {"slow": 1, "fast": 2}}
    return cfg, questions


def test_platform_pools_have_exact_tasks_stable_order_and_skip_cache(tmp_path, monkeypatch):
    cfg, questions = fixtures()
    original = collect.collect_one
    calls, finishes = [], []
    lock = Lock()
    second_fast_finished = Event()
    first_fast_entered = Event()
    active = Counter()
    max_active = Counter()

    def local_collect(q, p, chat_fn=None, sample_no=1):
        identity = (p["tag"], q["id"], sample_no)
        with lock:
            calls.append(identity)
            active[p["tag"]] += 1
            max_active[p["tag"]] = max(max_active[p["tag"]], active[p["tag"]])
        try:
            if identity == ("fast", "q1", 1):
                first_fast_entered.set()
                assert second_fast_finished.wait(3), "fast 的第二个工人没有推进"
            elif identity == ("fast", "q2", 1):
                assert first_fast_entered.wait(3), "fast 的第一个工人没有推进"
            result = original(q, p, chat_fn=fake_chat, sample_no=sample_no)
            with lock:
                finishes.append(identity)
            if identity == ("fast", "q2", 1):
                second_fast_finished.set()
            return result
        finally:
            with lock:
                active[p["tag"]] -= 1

    monkeypatch.setattr(collect, "collect_one", local_collect)
    # 不传 chat_fn，以真实进入独立池路径；只在 collect_one 边界注入模型桩。
    output = collect.run(cfg, questions, out_dir=tmp_path, log=lambda *args: None)
    expected = [(p["tag"], q["id"], s) for p in cfg["platforms"] for q in questions
                for s in range(1, p["samples"] + 1)]
    assert Counter(calls) == Counter(expected)
    assert len(calls) == len(set(calls)) == 16
    assert finishes.index(("fast", "q2", 1)) < finishes.index(("fast", "q1", 1))
    assert max_active["fast"] == 2
    assert max_active["slow"] == max_active["default"] == 1
    for p in cfg["platforms"]:
        assert [(r["question_id"], r["sample_no"]) for r in output[p["tag"]]] == [
            (q["id"], s) for q in questions for s in range(1, p["samples"] + 1)]
    assert len(list(tmp_path.glob("*/*.json"))) == 16

    calls.clear()
    replay = collect.run(cfg, questions, out_dir=tmp_path, log=lambda *args: None)
    assert calls == []
    assert replay == output


def test_missing_cache_resumes_only_one_sample(tmp_path, monkeypatch):
    cfg, questions = fixtures()
    original = collect.collect_one
    calls = []
    lock = Lock()

    def local_collect(q, p, chat_fn=None, sample_no=1):
        with lock:
            calls.append((p["tag"], q["id"], sample_no))
        return original(q, p, chat_fn=fake_chat, sample_no=sample_no)

    monkeypatch.setattr(collect, "collect_one", local_collect)
    before = collect.run(cfg, questions, out_dir=tmp_path, log=lambda *args: None)
    (tmp_path / "default/q3-2.json").unlink()
    calls.clear()
    after = collect.run(cfg, questions, out_dir=tmp_path, log=lambda *args: None)
    assert calls == [("default", "q3", 2)]
    assert {k: len(v) for k, v in before.items()} == {k: len(v) for k, v in after.items()}
    for tag, records in after.items():
        assert [(r["question_id"], r["sample_no"]) for r in records] == [
            (r["question_id"], r["sample_no"]) for r in before[tag]]


def test_slow_platform_does_not_hold_other_platform_worker(tmp_path, monkeypatch):
    cfg, questions = fixtures()
    cfg["platforms"] = cfg["platforms"][:2]
    cfg["collect_workers_by_platform"] = {"slow": 1, "fast": 1}
    original = collect.collect_one
    slow_entered, fast_done = Event(), Event()
    progression = []
    lock = Lock()

    def local_collect(q, p, chat_fn=None, sample_no=1):
        if p["tag"] == "slow" and q["id"] == "q1":
            slow_entered.set()
            assert fast_done.wait(3), "慢平台阻止了快平台推进"
        if p["tag"] == "fast":
            assert slow_entered.wait(3)
        result = original(q, p, chat_fn=fake_chat, sample_no=sample_no)
        with lock:
            progression.append((p["tag"], q["id"]))
        if p["tag"] == "fast" and q["id"] == "q4":
            fast_done.set()
        return result

    monkeypatch.setattr(collect, "collect_one", local_collect)
    output = collect.run(cfg, questions, out_dir=tmp_path, log=lambda *args: None)
    assert {tag: len(records) for tag, records in output.items()} == {"slow": 4, "fast": 4}
    assert progression.index(("fast", "q4")) < progression.index(("slow", "q1"))
    assert not list(tmp_path.glob("*/*.error.json"))
