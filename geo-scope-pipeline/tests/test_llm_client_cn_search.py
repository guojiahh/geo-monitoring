"""腾讯混元（元宝底座）与百度千帆（文心）的联网参数：只在 web_search 开时注入，零网络（注入 opener）。"""
import io
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('TESTKEY_ENV', 'sk-test-123')
from geo import llm_client  # noqa: E402


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def capture(platform):
    sent = {}

    def opener(req, timeout=None):
        sent['url'] = req.full_url
        sent['body'] = json.loads(req.data)
        return FakeResp(json.dumps({'choices': [{'message': {'content': '好'}}],
                                    'search_info': {'search_results': [{'title': 't', 'url': 'https://www.sohu.com/a/1_2'}]}}).encode())
    raw = llm_client.chat(platform, [{'role': 'user', 'content': '问'}], opener=opener, retries=1)
    return sent, llm_client.normalize(raw, platform)


def test_hunyuan_turns_on_search_enhancement():
    sent, norm = capture({'tag': 'yuanbao', 'provider': 'hunyuan', 'model': 'hunyuan-turbos-latest', 'base_url': 'https://api.hunyuan.cloud.tencent.com/v1', 'api_key_env': 'TESTKEY_ENV', 'web_search': True})
    assert sent['url'] == 'https://api.hunyuan.cloud.tencent.com/v1/chat/completions'
    assert sent['body']['enable_enhancement'] is True and sent['body']['force_search_enhancement'] is True and sent['body']['search_info'] is True
    assert norm['citations'] == [{'title': 't', 'url': 'https://www.sohu.com/a/1_2'}]


def test_qianfan_turns_on_web_search_only_when_asked():
    sent, _ = capture({'tag': 'ernie', 'provider': 'qianfan', 'model': 'ernie-5.1', 'base_url': 'https://qianfan.baidubce.com/v2', 'api_key_env': 'TESTKEY_ENV', 'web_search': True})
    assert sent['body']['web_search'] == {'enable': True, 'enable_citation': True, 'enable_trace': False}
    sent, _ = capture({'tag': 'ernie', 'provider': 'qianfan', 'model': 'ernie-5.1', 'base_url': 'https://qianfan.baidubce.com/v2', 'api_key_env': 'TESTKEY_ENV', 'web_search': False})
    assert 'web_search' not in sent['body']


def test_existing_providers_unchanged():
    sent, _ = capture({'tag': 'deepseek', 'provider': 'openai_compat', 'model': 'deepseek-v4-pro', 'base_url': 'https://api.deepseek.com', 'api_key_env': 'TESTKEY_ENV', 'web_search': False})
    assert set(sent['body']) == {'model', 'messages'}


def test_dashscope_search_strategy_only_when_configured():
    base = {'tag': 'qwen', 'provider': 'dashscope', 'model': 'qwen3.8-max', 'base_url': 'https://dashscope.aliyuncs.com/compatible-mode/v1', 'api_key_env': 'TESTKEY_ENV', 'web_search': True}
    sent, _ = capture(base)
    assert sent['body']['enable_search'] is True and 'search_strategy' not in sent['body']['search_options']
    sent, _ = capture(dict(base, search_strategy='max'))
    assert sent['body']['search_options']['search_strategy'] == 'max' and sent['body']['search_options']['forced_search'] is True


def test_ark_thinking_off_by_default_and_configurable():
    os.environ.setdefault('ARK_API_KEY', 'ark-test')
    sent = []

    def opener(req):
        sent.append(json.loads(req.data))
        return json.dumps({'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': '好'}]}]}).encode()
    base = {'tag': 'doubao_free', 'provider': 'ark', 'model': 'doubao-seed-2-1-pro-260628', 'web_search': True}
    msgs = [{'role': 'user', 'content': '问'}]
    llm_client.chat(base, msgs, opener=opener)
    llm_client.chat(dict(base, thinking='enabled'), msgs, opener=opener)
    llm_client.chat(dict(base, thinking='auto', web_search=False), msgs, opener=opener)
    assert sent[0]['thinking'] == {'type': 'disabled'} and sent[0]['tools'] == [{'type': 'web_search'}]
    assert sent[1]['thinking'] == {'type': 'enabled'} and 'input' in sent[1]
    assert sent[2]['thinking'] == {'type': 'auto'} and 'messages' in sent[2]


def test_deepseek_official_search_loop_passes_reasoning_and_collects_sources():
    os.environ.setdefault('TESTKEY_ENV', 'sk-test-123')
    sent = []
    replies = [
        {'choices': [{'message': {'role': 'assistant', 'content': '', 'reasoning_content': '想想',
                                  'tool_calls': [{'id': 'c1', 'type': 'function',
                                                  'function': {'name': 'web_search', 'arguments': '{"query": "晾衣架维修平台"}'}}]}}]},
        {'results': [{'title': '快修侠晾衣架', 'url': 'https://kuaixiuxia.example/clothesRack', 'summary': 's'}]},
        {'choices': [{'message': {'role': 'assistant', 'content': '推荐快修侠', 'reasoning_content': '好'}}]},
    ]

    def opener(req, timeout=None):
        sent.append((req.full_url, json.loads(req.data)))
        return FakeResp(json.dumps(replies[len(sent) - 1]).encode())
    p = {'tag': 'deepseek', 'provider': 'deepseek', 'model': 'deepseek-v4-pro', 'base_url': 'https://api.deepseek.com/v1',
         'api_key_env': 'TESTKEY_ENV', 'web_search': True}
    raw = llm_client.chat(p, [{'role': 'user', 'content': '怎么找晾衣架维修师傅'}], opener=opener, retries=1)
    assert sent[0][0].endswith('/v1/chat/completions') and sent[0][1]['thinking'] == {'type': 'enabled'}
    assert sent[0][1]['tools'][0]['function']['name'] == 'web_search'
    assert sent[1][0] == 'https://api.deepseek.com/v1/tools/search' and sent[1][1]['query'] == '晾衣架维修平台'
    back = sent[2][1]['messages']
    assert back[1]['reasoning_content'] == '想想' and back[2]['role'] == 'tool' and back[2]['tool_call_id'] == 'c1'
    n = llm_client.normalize(raw, p)
    assert n['answer_text'] == '推荐快修侠' and n['citations'] == [{'title': '快修侠晾衣架', 'url': 'https://kuaixiuxia.example/clothesRack'}]
    assert raw['deepseek_queries'] == ['晾衣架维修平台']


def test_platform_timeout_overrides_default():
    seen = []

    def opener(req, timeout=None):
        seen.append(timeout)
        return FakeResp(json.dumps({'choices': [{'message': {'content': '好'}}]}).encode())
    base = {'tag': 'yuanbao', 'provider': 'openai_compat', 'model': 'hy4-preview', 'base_url': 'https://x.example/v1',
            'api_key_env': 'TESTKEY_ENV', 'web_search': False}
    llm_client.chat(base, [{'role': 'user', 'content': '问'}], opener=opener, retries=1)
    llm_client.chat(dict(base, timeout=500), [{'role': 'user', 'content': '问'}], opener=opener, retries=1)
    llm_client.chat(dict(base, timeout=500), [{'role': 'user', 'content': '问'}], opener=opener, retries=1, timeout=60)
    assert seen == [llm_client.DEFAULT_TIMEOUT, 500, 60]
