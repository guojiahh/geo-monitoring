"""TokenHub 新版搜索参数与消息级信源适配，零网络。"""
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from geo import llm_client

os.environ['TOKENHUB_OFFLINE_TEST'] = 'offline-key'
sent = []


class Reply:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps({'choices': [{'message': {'role': 'assistant', 'content': '有依据的回答[1]',
            'search_results': [{'index': 1, 'name': '来源标题', 'url': 'https://example.org/source'}]}}]}).encode()


def opener(req, timeout=None):
    sent.append(json.loads(req.data))
    return Reply()


p = {'tag': 'yuanbao', 'provider': 'tokenhub', 'model': 'hy3',
     'base_url': 'https://tokenhub.tencentmaas.com/v1', 'api_key_env': 'TOKENHUB_OFFLINE_TEST',
     'web_search': True, 'reasoning_effort': 'low', 'search_source': 'lite'}
raw = llm_client.chat(p, [{'role': 'user', 'content': '新闻'}], opener=opener)
assert sent[0]['web_search_options'] == {'enable': True, 'search_source': 'lite'}
assert sent[0]['reasoning_effort'] == 'low'
assert llm_client.normalize(raw, p)['citations'] == [{'title': '来源标题', 'url': 'https://example.org/source'}]
llm_client.chat(dict(p, web_search=False), [{'role': 'user', 'content': '你好'}], opener=opener)
assert 'web_search_options' not in sent[1]
print('TokenHub 搜索参数及信源核验通过')
