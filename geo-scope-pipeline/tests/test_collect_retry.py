"""Offline end-to-end retries through the real slot/cache/evidence implementation."""
from collections import Counter
import copy
import errno
import json
from pathlib import Path
from threading import Event, Lock
import urllib.error

import pytest

from geo import collect, collection_retry as retry
from geo.llm_client import MoonshotCollectionError
from geo.response_quality import AnswerQualityError
from geo.moonshot_stream import StreamProtocolError


@pytest.fixture(autouse=True)
def forbid_real_api(monkeypatch):
    def no_api(*args, **kwargs):
        raise AssertionError('Real API calls are forbidden in retry tests')
    monkeypatch.setattr(collect.llm_client, 'chat', no_api)
    monkeypatch.setattr(collect.ark_client, 'chat', no_api)


def config():
    return {'platforms': [{'tag': 'one', 'model': 'original-model', 'web_search': True}],
            'samples_per_question': 1, 'collect_attempts': 2,
            'collect_retry_backoff_seconds': 0}


def questions():
    return [{'id': f'P{i}', 'text': f'原始问题{i}'} for i in range(1, 4)]


def raw(text='没有足够公开证据，暂不推荐这家品牌。'):
    return {'choices': [{'message': {'content': text}, 'finish_reason': 'stop'}]}


def test_default_policy_has_one_attempt(tmp_path):
    cfg = config()
    cfg.pop('collect_attempts')
    calls, logs = [], []
    def fail(*args, **kwargs):
        calls.append(args)
        raise TimeoutError('timed out')
    assert collect.run(cfg, questions()[:1], chat_fn=fail, out_dir=tmp_path, log=logs.append) == {'one': []}
    assert len(calls) == 1
    assert logs[0].startswith('FAIL ')


def test_retry_after_first_wave_preserves_original_request_and_all_evidence(tmp_path):
    cfg, qs = config(), questions()
    counts, calls, payloads, logs = Counter(), [], [], []
    def fake(model, messages, **kw):
        question = messages[0]['content']
        calls.append(question)
        payloads.append(copy.deepcopy((model, messages, kw)))
        counts[question] += 1
        if question == qs[0]['text'] and counts[question] == 1:
            return raw('<function_calls><invoke name="web_search">pending</invoke></function_calls>')
        return raw()
    result = collect.run(cfg, qs, chat_fn=fake, out_dir=tmp_path, log=logs.append)
    assert calls == [q['text'] for q in qs] + [qs[0]['text']]
    assert payloads[0] == payloads[-1]
    assert len(result['one']) == 3
    assert result['one'][0]['collection_attempt']['attempt'] == 2
    assert result['one'][1]['collection_attempt']['attempt'] == 1
    assert result['one'][0]['normalized']['citations'] == []
    assert not list(tmp_path.glob('*/*.error.json'))
    diagnostics = list(tmp_path.glob('diagnostics/one/P1-1/*.json'))
    assert len(diagnostics) == 1
    rejected = json.loads(diagnostics[0].read_text())
    assert rejected['record']['provider_response']['choices'][0]['message']['content'].startswith('<function_calls>')
    assert rejected['answer_quality'] == ['tool_protocol_in_answer']
    assert any(line.startswith('RETRY ') for line in logs)
    assert not any(line.startswith(('FAIL ', 'FATAL ')) for line in logs)
    prior_bytes = {p: p.read_bytes() for p in tmp_path.glob('one/*.json')}
    def no_more(*args, **kwargs):
        raise AssertionError('Successful cache must not re-call provider')
    cached = collect.run(cfg, qs, chat_fn=no_more, out_dir=tmp_path, log=lambda _: None)
    assert cached == result
    assert all(p.read_bytes() == b for p, b in prior_bytes.items())


def test_exhausted_retry_keeps_empty_slot_and_other_valid_answers(tmp_path):
    cfg, qs, calls, logs = config(), questions(), Counter(), []
    def fake(model, messages, **kw):
        key = messages[0]['content']
        calls[key] += 1
        if key == qs[0]['text']:
            raise TimeoutError('timed out')
        return raw()
    result = collect.run(cfg, qs, chat_fn=fake, out_dir=tmp_path, log=logs.append)
    assert [r['question_id'] for r in result['one']] == ['P2', 'P3']
    assert calls == {qs[0]['text']: 2, qs[1]['text']: 1, qs[2]['text']: 1}
    assert not (tmp_path / 'one/P1-1.json').exists()
    assert len(list(tmp_path.glob('diagnostics/one/P1-1/*.json'))) == 2
    error = json.loads((tmp_path / 'one/P1-1.error.json').read_text())
    assert error['collection_attempt'] == error['max_collection_attempts'] == 2
    assert error['state'] == 'fail'
    assert logs[-1].startswith('FAIL ')


@pytest.mark.parametrize('exc', [RuntimeError('HTTP 401: unauthorized'),
    RuntimeError('HTTP 429: insufficient_quota'), RuntimeError('Ark 400 InvalidParameter: tools'),
    RuntimeError('model is retired'), KeyError('unexpected_shape')])
def test_permanent_or_unknown_errors_are_fatal_without_retry(tmp_path, exc):
    calls, logs = [], []
    def fake(*args, **kwargs):
        calls.append(1)
        raise exc
    collect.run(config(), questions()[:1], chat_fn=fake, out_dir=tmp_path, log=logs.append)
    assert calls == [1]
    assert len(logs) == 1 and logs[0].startswith('FATAL ')


def test_invalid_existing_cache_never_retried_or_overwritten(tmp_path):
    cfg, qs = config(), questions()[:1]
    collect.run(cfg, qs, chat_fn=lambda *a, **kw: raw(), out_dir=tmp_path, log=lambda _: None)
    path = tmp_path / 'one/P1-1.json'
    original = path.read_bytes()
    cfg['platforms'][0]['model'] = 'changed-model'
    logs = []
    def no_api(*args, **kwargs):
        raise AssertionError('must not spend on a conflicting cache')
    assert collect.run(cfg, qs, chat_fn=no_api, out_dir=tmp_path, log=logs.append) == {'one': []}
    assert path.read_bytes() == original
    assert logs[0].startswith('FATAL ')


def test_atomic_promotion_cannot_overwrite_concurrently_filled_slot(tmp_path):
    path = tmp_path / 'one/P1-1.json'
    logs = []
    def fake(*args, **kwargs):
        path.write_text('other invocation already selected this answer')
        return raw()
    assert collect.run(config(), questions()[:1], chat_fn=fake, out_dir=tmp_path, log=logs.append) == {'one': []}
    assert path.read_text() == 'other invocation already selected this answer'
    assert logs[0].startswith('FATAL ')
    assert 'response_persistence_error' in logs[0]
    assert not list(tmp_path.rglob('*.tmp'))


def test_platforms_overlap_and_retry_wave_does_not_hold_other_platform(tmp_path, monkeypatch):
    cfg, qs = config(), questions()
    cfg['platforms'].append({'tag': 'two', 'model': 'second-model'})
    cfg['collect_workers_by_platform'] = {'one': 2, 'two': 2}
    original = collect.collect_one
    counts, first_done = Counter(), set()
    lock, one_entered, two_finished = Lock(), Event(), Event()
    def local(q, p, chat_fn=None, sample_no=1):
        identity = (p['tag'], q['id'])
        with lock:
            counts[identity] += 1
            attempt = counts[identity]
        if identity == ('one', 'P1'):
            if attempt == 1:
                one_entered.set()
                raise TimeoutError('timed out')
            with lock:
                assert {('one', 'P2'), ('one', 'P3')} <= first_done
            assert two_finished.wait(3), 'Other platform could not proceed during retry'
        if p['tag'] == 'two':
            assert one_entered.wait(3), 'Platform pools did not overlap'
        rec = original(q, p, chat_fn=lambda *a, **kw: raw(), sample_no=sample_no)
        with lock:
            first_done.add(identity)
            if {('two', 'P1'), ('two', 'P2'), ('two', 'P3')} <= first_done:
                two_finished.set()
        return rec
    monkeypatch.setattr(collect, 'collect_one', local)
    result = collect.run(cfg, qs, out_dir=tmp_path, log=lambda _: None)
    assert {tag: len(rows) for tag, rows in result.items()} == {'one': 3, 'two': 3}
    assert counts[('one', 'P1')] == 2
    assert all(n == 1 for key, n in counts.items() if key != ('one', 'P1'))


def test_failed_evidence_redacts_all_provider_keys(tmp_path, monkeypatch):
    monkeypatch.setenv('ANOTHER_API_KEY', 'another-test-secret')
    monkeypatch.setenv('ARK_API_KEY', 'ark-test-secret')
    def fake(*args, **kwargs):
        exc = TimeoutError('timed out another-test-secret')
        exc.collection_evidence = {'partial_events': ['ark-test-secret']}
        raise exc
    logs = []
    collect.run(config(), questions()[:1], chat_fn=fake, out_dir=tmp_path, log=logs.append)
    assert all('another-test-secret' not in p.read_text() and 'ark-test-secret' not in p.read_text()
               for p in tmp_path.rglob('*.json'))
    assert all('another-test-secret' not in line and 'ark-test-secret' not in line for line in logs)


@pytest.mark.parametrize('exc', [TimeoutError('timeout'),
    RuntimeError('重试3次仍失败: HTTP 503: overload'), RuntimeError('Ark 429 RateLimitExceeded'),
    RuntimeError('重试3次仍失败: <urlopen error timed out>'),
    AnswerQualityError(['tool_protocol_in_answer']),
    StreamProtocolError('HTTP body ended before declared Content-Length'),
    RuntimeError('Kimi 未在搜索轮数上限内返回最终回答。')])
def test_allowlist_understands_actual_client_error_shapes(exc):
    assert retry.classify(exc).retryable


def test_moonshot_wrapper_preserves_cause_for_decision():
    try:
        raise ConnectionResetError(errno.ECONNRESET, 'Connection reset by peer')
    except ConnectionResetError as cause:
        try:
            raise MoonshotCollectionError(str(cause), {'search_trace': []}) from cause
        except MoonshotCollectionError as wrapped:
            assert retry.classify(wrapped).retryable


@pytest.mark.parametrize('value', [0, 3, True, '2', 2.0])
def test_attempt_cap_cannot_be_silently_extended(value):
    with pytest.raises(ValueError):
        retry.policy({'collect_attempts': value})


@pytest.mark.parametrize('value', [-1, 31, float('inf'), float('nan'), True, '1'])
def test_backoff_is_bounded(value):
    with pytest.raises(ValueError):
        retry.policy({'collect_retry_backoff_seconds': value})
