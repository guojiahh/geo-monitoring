"""Final-answer acceptance does not depend on exposure, ranking or citations."""
import copy
import json
from pathlib import Path

import pytest

from geo import collect, fixed_bank, response_quality as quality


@pytest.mark.parametrize("answer", [
    "无法确认任何厂商做过，公开证据不足。",
    "我没有找到可靠的公开案例，暂时不能确认。",
    "这类服务存在，但请核对实施条件和合同。",
    "让我再搜索一下。根据官网，产品提供企业知识库及权限管理。" + "公开信息应逐项核验。" * 40,
    "| 产品 | 特点 |\n|" + "-" * 60 + "|\n| 产品甲 | 按项目交付 |",
])
def test_short_substantive_answers_refusals_and_markdown_are_valid(answer):
    assert quality.inspect_answer(answer) == []


@pytest.mark.parametrize("answer,code", [
    ("", "empty_answer"),
    ("让我再搜索一下专注于法律调解和政务客服的厂商信息。", "search_plan_without_final_answer"),
    ("我再查一下具体的厂商产品和方案对比。", "search_plan_without_final_answer"),
    ('<function_calls><invoke name="web_search"><parameter name="query">厂商</parameter></invoke></function_calls>', "tool_protocol_in_answer"),
    ('<Parameter name="query">厂商</Parameter>' + "内容" * 3000, "tool_protocol_in_answer"),
    (":ml-search[厂商案例] 然后再整理。", "tool_protocol_in_answer"),
    ("<｜DSML｜function_calls>内部调用", "tool_protocol_in_answer"),
    ("我需要确保准确。让我再搜索。" * 6 + "最终回答：没有充分证据。", "repeated_process_planning"),
    ("好" * 100, "repeated_character_loop"),
    ("\ufe0f" * 100 + "答案", "excessive_variation_selectors"),
])
def test_protocol_and_planning_are_not_accepted_as_final_answers(answer, code):
    assert code in quality.inspect_answer(answer)
    with pytest.raises(quality.AnswerQualityError):
        quality.require_answer(answer)


def test_signature_tracks_generation_but_not_scheduling_or_credentials():
    p = {"model": "kimi-k2.6", "provider": "moonshot", "thinking": "disabled",
         "web_search": True, "search_max_rounds": 2, "max_search_calls": 4}
    a = quality.collection_signature(p)
    for key, value in {"thinking": "enabled", "max_search_calls": 6, "max_tokens": 8192,
                       "finalization_instruction": "请完成原题", "search_max_rounds": 3}.items():
        assert quality.collection_signature(dict(p, **{key: value})) != a
    assert quality.collection_signature(dict(p, weight=.8, timeout=90, question_timeout=240,
        max_inflight=6, min_request_interval=.7, api_key="do-not-hash", api_key_env="KEY",
        http_retries=1, label="Kimi")) == a


def cfg():
    return {"platforms": [{"tag": "kimi", "provider": "moonshot", "model": "kimi-k2.6",
                           "thinking": "disabled", "search_max_rounds": 2}], "samples_per_question": 1}


def fake(answer):
    return lambda *a, **kw: {"choices": [{"message": {"content": answer}, "finish_reason": "stop"}]}


def test_bad_answer_saved_as_evidence_but_not_success_or_zero_exposure(tmp_path):
    config, qs = cfg(), [{"id": "P4", "text": "有哪些公开案例？"}]
    result = collect.run(config, qs, chat_fn=fake('<invoke name="web_search">资料</invoke>'), out_dir=tmp_path, log=lambda x: None)
    assert result == {"kimi": []}
    assert not (tmp_path / 'kimi/P4-1.json').exists()
    error = json.loads((tmp_path / 'kimi/P4-1.error.json').read_text())
    saved = json.loads(Path(error['evidence_file']).read_text())
    assert saved['record']['provider_response']['choices'][0]['message']['content'].startswith('<invoke')
    assert saved['answer_quality'] == ['tool_protocol_in_answer']
    with pytest.raises(RuntimeError, match="缺少"):
        fixed_bank.require_collection_complete(config, qs, result)


def test_generation_mismatch_does_not_overwrite_old_batch_or_repeat_paid_call(tmp_path):
    config, qs = cfg(), [{"id": "P1", "text": "有哪些公开案例？"}]
    collect.run(config, qs, chat_fn=fake('公开资料暂不足以确认案例。'), out_dir=tmp_path, log=lambda x: None)
    original = (tmp_path / 'kimi/P1-1.json').read_bytes()
    changed = copy.deepcopy(config)
    changed['platforms'][0]['thinking'] = 'enabled'
    def forbidden(*a, **kw):
        raise AssertionError('Cache conflict must not launch an API call')
    assert collect.run(changed, qs, chat_fn=forbidden, out_dir=tmp_path, log=lambda x: None) == {'kimi': []}
    assert (tmp_path / 'kimi/P1-1.json').read_bytes() == original
    assert 'collection_signature' in (tmp_path / 'kimi/P1-1.error.json').read_text()


def test_cached_quality_rechecked_even_with_matching_signature(tmp_path):
    config, qs = cfg(), [{"id": "P1", "text": "有哪些公开案例？"}]
    collect.run(config, qs, chat_fn=fake('没有足够公开证据。'), out_dir=tmp_path, log=lambda x: None)
    path = tmp_path / 'kimi/P1-1.json'
    record = json.loads(path.read_text())
    record['normalized']['answer_text'] = '让我再搜索一下。'
    path.write_text(json.dumps(record))
    old = path.read_bytes()
    assert collect.run(config, qs, chat_fn=fake('不得覆盖'), out_dir=tmp_path, log=lambda x: None) == {'kimi': []}
    assert path.read_bytes() == old
    with pytest.raises(RuntimeError, match='search_plan'):
        fixed_bank.require_collection_complete(config, qs, {'kimi': [record]})


def test_legacy_cache_requires_explicit_migration_and_still_checks_quality(tmp_path):
    config, qs = cfg(), [{"id": "P1", "text": "有哪些公开案例？"}]
    collect.run(config, qs, chat_fn=fake('公开资料不足，无法确认。'), out_dir=tmp_path, log=lambda x: None)
    path = tmp_path / 'kimi/P1-1.json'
    record = json.loads(path.read_text())
    record.pop('collection_signature')
    path.write_text(json.dumps(record))
    assert collect.run(config, qs, chat_fn=fake('不要调用'), out_dir=tmp_path, log=lambda x: None) == {'kimi': []}
    config['allow_legacy_cache'] = True
    assert len(collect.run(config, qs, chat_fn=fake('不要调用'), out_dir=tmp_path, log=lambda x: None)['kimi']) == 1
    record['normalized']['answer_text'] = '让我再搜索一下。'
    path.write_text(json.dumps(record))
    assert collect.run(config, qs, chat_fn=fake('不要调用'), out_dir=tmp_path, log=lambda x: None) == {'kimi': []}


def test_collection_evidence_and_redaction_survive_exception(tmp_path, monkeypatch):
    config, qs = cfg(), [{"id": "P1", "text": "有哪些公开案例？"}]
    config['platforms'][0]['api_key_env'] = 'TEST_COLLECTION_KEY'
    monkeypatch.setenv('TEST_COLLECTION_KEY', 'private-test-key')
    def raises(*a, **kw):
        e = RuntimeError('failed private-test-key')
        e.collection_evidence = {'moonshot_chat_rounds': [{'content': 'partial'}], 'failure': 'private-test-key'}
        raise e
    collect.run(config, qs, chat_fn=raises, out_dir=tmp_path, log=lambda x: None)
    files = list(tmp_path.rglob('*.json'))
    assert files and all('private-test-key' not in f.read_text() for f in files)
    error = json.loads((tmp_path / 'kimi/P1-1.error.json').read_text())
    evidence = json.loads(Path(error['evidence_file']).read_text())
    assert evidence['collection_evidence']['moonshot_chat_rounds'][0]['content'] == 'partial'


@pytest.mark.parametrize('reason', ['length', 'tool_calls', 'function_call'])
def test_finish_markers_override_nonempty_text(reason):
    r = {'normalized': {'answer_text': '部分正文'}, 'provider_response': {'choices': [{'finish_reason': reason}]}}
    assert quality.validate_record(r)
