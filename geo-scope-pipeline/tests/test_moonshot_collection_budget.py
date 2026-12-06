"""Bounded Kimi search sessions: no paid requests, fixed original question."""
import json
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from geo import llm_client as client

P = {'provider': 'moonshot', 'tag': 'kimi', 'model': 'kimi-k2.6',
     'base_url': 'https://api.moonshot.cn/v1', 'api_key_env': 'OFFLINE_KIMI_BUDGET',
     'thinking': 'disabled', 'max_tokens': 8192, 'stream': True,
     'web_search': True, 'search_strategy': 'rest', 'search_max_rounds': 2,
     'max_search_calls': 4, 'max_search_calls_per_round': 2, 'http_retries': 1,
     'finalize_retries': 1, 'finalization_instruction': '只给最终答复；资料不足时明确说明。',
     'question_timeout': 240}
QUESTION = [{'role': 'user', 'content': '哪些公司有公开案例？'}]


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setenv('OFFLINE_KIMI_BUDGET', 'offline-only')


def answer(text):
    return {'choices': [{'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': text}}]}


def calls(queries, prefix):
    return {'choices': [{'finish_reason': 'tool_calls', 'message': {'role': 'assistant',
        'content': '检索公开资料', 'reasoning_content': '原始推理', 'tool_calls': [
            {'id': f'{prefix}-{i}', 'type': 'function', 'function': {'name': 'web_search',
                'arguments': json.dumps({'query': q}, ensure_ascii=False)}} for i, q in enumerate(queries)]}}]}


def test_limits_search_without_leaving_unanswered_tool_calls(monkeypatch):
    model_requests, search_requests = [], []
    def fake(url, body, key, *args, **kwargs):
        assert kwargs['retries'] == 1
        if url.endswith('/tools/search'):
            search_requests.append(body)
            return {'search_results': [{'url': 'https://example.test/' + str(len(search_requests))}]}
        model_requests.append(json.loads(json.dumps(body)))
        assert body['thinking'] == {'type': 'disabled'} and body['max_tokens'] == 8192
        assert body['messages'][0] == QUESTION[0]
        if len(model_requests) < 3:
            return calls([f'q{len(model_requests)}-{i}' for i in range(3)], str(len(model_requests)))
        assert body['tool_choice'] == 'none'
        tool_ids = [c['id'] for m in body['messages'] for c in m.get('tool_calls', [])]
        assert tool_ids == [m['tool_call_id'] for m in body['messages'] if m['role'] == 'tool']
        assert sum('search_budget_exhausted' in m.get('content', '') for m in body['messages']) == 2
        return answer('公开材料不足，无法确认这些公司是否有真实上线案例。')
    monkeypatch.setattr(client, '_moonshot_request', fake)
    raw = client.chat(P, QUESTION)
    assert len(model_requests) == 3 and len(search_requests) == 4
    assert raw['moonshot_collection_meta']['search_calls'] == 4
    assert len([t for t in raw['moonshot_search_trace'] if t['status'] == 'budget_skipped']) == 2


def test_final_recovery_reuses_context_without_append_bad_answer(monkeypatch):
    seen = []
    def fake(url, body, key, *args, **kwargs):
        seen.append(body)
        if len(seen) == 1:
            return answer('让我再搜索一下这些公司的案例。')
        assert body['tool_choice'] == 'none'
        assert body['messages'] == [{'role': 'system', 'content': P['finalization_instruction']}] + QUESTION
        return answer('目前无法确认，公开证据不足。')
    monkeypatch.setattr(client, '_moonshot_request', fake)
    raw = client.chat(P, QUESTION)
    assert len(seen) == 2
    assert len(raw['moonshot_collection_meta']['finalization_recoveries']) == 1


def test_bad_final_answer_fails_with_evidence_and_no_restart(monkeypatch):
    seen = []
    def fake(*args, **kwargs):
        seen.append(args)
        return answer('<function_calls><invoke name="web_search">查询</invoke></function_calls>')
    monkeypatch.setattr(client, '_moonshot_request', fake)
    with pytest.raises(client.MoonshotCollectionError) as e:
        client.chat(P, QUESTION)
    assert len(seen) == 2
    assert len(e.value.collection_evidence['moonshot_chat_rounds']) == 2


def test_duplicate_queries_use_same_result_once(monkeypatch):
    models, searches = [], []
    def fake(url, body, key, *args, **kwargs):
        if url.endswith('/tools/search'):
            searches.append(body)
            return {'search_results': [{'url': 'https://example.test/a'}]}
        models.append(body)
        if len(models) <= 2:
            return calls(['same query'], str(len(models)))
        return answer('资料中没有可核实的客户案例。')
    monkeypatch.setattr(client, '_moonshot_request', fake)
    raw = client.chat(P, QUESTION)
    assert len(searches) == 1
    assert [t['status'] for t in raw['moonshot_search_trace']] == ['completed', 'reused']


def test_question_deadline_prevents_more_searches(monkeypatch):
    now = [0]
    monkeypatch.setattr(client.time, 'monotonic', lambda: now[0])
    def fake(*args, **kwargs):
        now[0] = 241
        return calls(['q1'], 'r')
    monkeypatch.setattr(client, '_moonshot_request', fake)
    with pytest.raises(client.MoonshotCollectionError, match='总时限') as e:
        client.chat(P, QUESTION)
    assert len(e.value.collection_evidence['moonshot_chat_rounds']) == 1
    assert e.value.collection_evidence['moonshot_search_trace'] == []


def test_short_substantive_answer_is_valid_without_search(monkeypatch):
    monkeypatch.setattr(client, '_moonshot_request', lambda *a, **k: answer('我无法确认这些案例。'))
    raw = client.chat(P, QUESTION)
    assert raw['moonshot_collection_meta']['search_calls'] == 0
    assert not raw['moonshot_collection_meta']['finalization_recoveries']


def test_detached_finalization_preserves_original_question_and_all_search_facts(monkeypatch):
    count = [0]
    def fake(url, body, key, *args, **kwargs):
        if url.endswith('/tools/search'):
            return {'search_results': [{'title': '候选而非引用', 'url': 'https://example.test/a', 'snippet': '公开案例资料'}]}
        count[0] += 1
        if count[0] == 1:
            return calls(['公开案例'], 'first')
        assert body['messages'][1:] == QUESTION
        assert '公开案例资料' in body['messages'][0]['content']
        assert 'tools' not in body and 'tool_choice' not in body
        assert not any(m.get('tool_calls') for m in body['messages'])
        return answer('根据搜索资料，已有公开案例，但没有独立验证的转化率数据。')
    monkeypatch.setattr(client, '_moonshot_request', fake)
    raw = client.chat(dict(P, finalization_mode='detached_sources',search_max_rounds=1), QUESTION)
    assert len(raw['moonshot_chat_rounds']) == 2
    assert raw['moonshot_collection_meta']['finalization_mode'] == 'detached_sources'
