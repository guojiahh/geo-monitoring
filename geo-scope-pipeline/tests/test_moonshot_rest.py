"""新版 Kimi REST 搜索的离线协议测试；不访问网络，不读取真实密钥。"""
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from geo import llm_client, searches

os.environ['MOONSHOT_OFFLINE_TEST_KEY'] = 'offline-only'
platform = {
    'provider': 'moonshot', 'tag': 'kimi', 'model': 'kimi-k3.1-pro',
    'base_url': 'https://api.moonshot.cn/v1', 'api_key_env': 'MOONSHOT_OFFLINE_TEST_KEY',
    'web_search': True, 'search_strategy': 'rest',
    'max_completion_tokens': 32768, 'reasoning_effort': 'low',
}


class Reply:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.body).encode()


assistant = {
    'role': 'assistant', 'content': None, 'reasoning_content': '需要检索事实',
    'tool_calls': [{'id': 'call-1', 'type': 'function',
                    'function': {'name': 'web_search', 'arguments': '{"query":"公开品牌资料"}'}}],
}
requests = []


def opener(req, timeout=None):
    body = json.loads(req.data)
    requests.append((req.full_url, body))
    if len(requests) == 1:
        assert body['tools'][0]['type'] == 'function'
        assert body['max_completion_tokens'] == 32768 and 'max_tokens' not in body
        assert body['reasoning_effort'] == 'low'
        return Reply({'choices': [{'finish_reason': 'tool_calls', 'message': assistant}]})
    if len(requests) == 2:
        assert req.full_url == 'https://api.moonshot.cn/v1/tools/search'
        assert body == {'text_query': '公开品牌资料', 'limit': 5, 'timeout_seconds': 30}
        return Reply({'search_results': [{'title': '候选页', 'url': 'https://example.org/a', 'snippet': '资料'}]})
    assert body['messages'][1] == assistant, 'K3 的完整推理消息不能丢失'
    assert body['messages'][2]['tool_call_id'] == 'call-1'
    assert json.loads(body['messages'][2]['content'])['search_results'][0]['title'] == '候选页'
    return Reply({'choices': [{'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': '根据资料整理回答。'}}]})


raw = llm_client.chat(platform, [{'role': 'user', 'content': '查询资料'}], opener=opener)
assert len(requests) == 3
assert len(raw['moonshot_chat_rounds']) == 2
assert raw['moonshot_search_trace'][0]['response']['search_results']
assert searches.extract_calls(raw) == [{'query': '公开品牌资料', 'status': 'completed'}]
assert llm_client.normalize(raw, platform)['citations'] == [], '候选检索页不能冒充最终引用'

single = []


def no_search(req, timeout=None):
    single.append(json.loads(req.data))
    return Reply({'choices': [{'finish_reason': 'stop', 'message': {'content': '普通回答'}}]})


llm_client.chat(dict(platform, web_search=False), [{'role': 'user', 'content': '你好'}], opener=no_search)
assert len(single) == 1 and 'tools' not in single[0]
assert searches.extract_calls({'moonshot_search_trace': [{'query': '伪记录', 'status': 'completed'}]}) == []


def truncated(req, timeout=None):
    return Reply({'choices': [{'finish_reason': 'length', 'message': {'content': '不完整'}}]})


try:
    llm_client.chat(platform, [{'role': 'user', 'content': '资料'}], opener=truncated)
    raise AssertionError('截断回答应拒绝作为有效样本')
except RuntimeError as exc:
    assert '不完整' in str(exc)

print('Kimi REST 搜索离线协议核验通过')
