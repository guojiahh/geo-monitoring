"""千问多模态原生 SSE 保留首包搜索来源，并正确合并增量回答。零网络。"""
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from geo import llm_client, response_quality

os.environ['DASHSCOPE_OFFLINE_TEST_KEY'] = 'offline-key'
source = {'title': '真实来源', 'url': 'https://example.org/source'}
events = [
    {'output': {'choices': [], 'search_info': {'search_results': [source]}}, 'usage': {}},
    {'output': {'choices': [{'message': {'content': [], 'reasoning_content': '检索思考'}, 'finish_reason': 'null'}]}},
    {'output': {'choices': [{'message': {'content': [{'text': '你好'}]}, 'finish_reason': 'null'}]}},
    {'output': {'choices': [{'message': {'content': [{'text': '世界'}]}, 'finish_reason': 'stop'}]},
     'usage': {'output_tokens': 4, 'plugins': {'search': {'count': 1}}}, 'request_id': 'test-request'},
]
data = ''.join('data:' + json.dumps(e, ensure_ascii=False) + '\n\n' for e in events).encode()


class Reply:
    def __init__(self, body=data):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.body


def opener(req, timeout=None):
    headers = {k.lower(): v for k, v in req.header_items()}
    assert headers['x-dashscope-sse'] == 'enable'
    body = json.loads(req.data)
    assert body['input']['messages'][0]['content'] == [{'text': '测试'}]
    assert body['parameters']['enable_search'] is True
    assert body['parameters']['incremental_output'] is True
    assert body['parameters']['search_options']['search_strategy'] == 'max'
    return Reply()


p = {'provider': 'dashscope', 'api_format': 'native', 'model': 'qwen3.8-max',
     'native_api_url': 'https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation',
     'api_key_env': 'DASHSCOPE_OFFLINE_TEST_KEY', 'web_search': True, 'search_strategy': 'max'}
raw = llm_client.chat(p, [{'role': 'user', 'content': '测试'}], opener=opener)
normal = llm_client.normalize(raw, p)
assert normal == {'answer_text': '你好世界', 'citations': [source]}
assert raw['output']['choices'][0]['finish_reason'] == 'stop'
assert raw['usage']['plugins']['search']['count'] == 1
assert len(raw['dashscope_events']) == 4
assert llm_client.normalize({'output': {'choices': [{'message': {'content': [{'text': '普通回复'}]}}]}}, p)['answer_text'] == '普通回复'

# A clean EOF or [DONE] after partial text does not prove answer completion.
partial_bodies = []
for fields in ({}, {'finish_reason': None}, {'finish_reason': 'null'}):
    partial = {'output': {'choices': [dict(
        message={'content': [{'text': '产品有三个优势：首先'}]}, **fields)]}}
    body = ('data:' + json.dumps(partial, ensure_ascii=False) + '\n\n').encode()
    partial_bodies.append(body)
    for suffix in (b'', b'data: [DONE]\n\n'):
        try:
            llm_client.decode_response(body + suffix)
        except RuntimeError as exc:
            assert 'finish_reason' in str(exc)
        else:
            raise AssertionError('Partial DashScope SSE must not be accepted')

# The transport retries a truncated first response and returns only the
# subsequent complete answer, retaining its sources and usage.
replies = iter([partial_bodies[0], data])
attempts = []


def retry_opener(req, timeout=None):
    attempts.append(req)
    return Reply(next(replies))


with patch.object(llm_client.time, 'sleep'):
    retried = llm_client.chat(p, [{'role': 'user', 'content': '测试'}],
                             opener=retry_opener, retries=2)
assert len(attempts) == 2
assert llm_client.normalize(retried, p) == normal
assert retried['usage'] == raw['usage']

# Preserve terminal truncation markers for the existing quality rejection.
limited = {'output': {'choices': [{'message': {'content': [{'text': '部分回答'}]},
                                  'finish_reason': 'length'}]}}
limited_raw = llm_client.decode_response('data:' + json.dumps(limited) + '\n\n')
assert limited_raw['output']['choices'][0]['finish_reason'] == 'length'
assert 'truncated_response' in response_quality.validate_record({
    'provider_response': limited_raw, 'normalized': llm_client.normalize(limited_raw, p)})
print('千问原生 SSE 与搜索证据离线验证通过')
