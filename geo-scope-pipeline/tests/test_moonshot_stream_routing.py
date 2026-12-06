"""显式 Kimi stream 配置的真实路由/排队集成测试；假 HTTP、假时钟。"""
import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from geo import llm_client, moonshot_stream

PLATFORM = {'provider':'moonshot', 'tag':'kimi', 'model':'kimi-k2.6',
            'base_url':'https://api.moonshot.cn/v1', 'api_key_env':'OFFLINE_KIMI_STREAM',
            'web_search':False, 'max_tokens':32768, 'min_request_interval':21,
            'max_inflight':1}
MESSAGES = [{'role':'user','content':'逐字原题'}]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv('OFFLINE_KIMI_STREAM','offline-only-key')
    monkeypatch.setattr(llm_client,'_MOONSHOT_LIMITERS',{})
    clock = {'now':0.0}
    monkeypatch.setattr(llm_client.time,'monotonic',lambda:clock['now'])
    def sleep(delay):
        clock['now'] += delay
    monkeypatch.setattr(llm_client.time,'sleep',sleep)
    return clock


def sse(delta, finish='stop'):
    frames = [
        {'id':'offline-id','model':'kimi-k2.6','choices':[{'index':0,'delta':delta,'finish_reason':None}]},
        {'id':'offline-id','model':'kimi-k2.6','choices':[{'index':0,'delta':{},'finish_reason':finish}]},
    ]
    return io.BytesIO((''.join('data: '+json.dumps(f,ensure_ascii=False)+'\n\n' for f in frames)
                       +'data: [DONE]\n\n').encode())


@pytest.mark.parametrize('setting',[None,False])
def test_default_or_disabled_stream_keeps_json_transport(monkeypatch,setting):
    def forbidden(*args,**kwargs):
        raise AssertionError('未显式开启时不得调用 SSE helper')
    monkeypatch.setattr(moonshot_stream,'stream_post',forbidden)
    def opener(req,timeout=None):
        body=json.loads(req.data)
        assert 'stream' not in body
        return io.BytesIO(b'{"choices":[{"message":{"content":"ordinary"}}]}')
    raw=llm_client.chat(dict(PLATFORM,stream=setting),MESSAGES,opener=opener)
    assert raw['choices'][0]['message']['content']=='ordinary'


def test_explicit_stream_uses_sse_and_holds_queue_slot():
    def opener(req,timeout=None):
        body=json.loads(req.data)
        assert body=={'model':'kimi-k2.6','messages':MESSAGES,'max_tokens':32768,'stream':True}
        model_limiter=next(v for (_,bucket),v in llm_client._MOONSHOT_LIMITERS.items() if bucket=='model')
        assert model_limiter.active==1
        return sse({'role':'assistant','reasoning_content':'分析','content':'正常回答'})
    raw=llm_client.chat(dict(PLATFORM,stream=True),MESSAGES,opener=opener)
    assert raw['moonshot_stream_done'] is True
    assert llm_client.normalize(raw,PLATFORM)['answer_text']=='正常回答'
    assert all(v.active==0 for v in llm_client._MOONSHOT_LIMITERS.values())


def test_rest_search_stays_json_between_streamed_model_rounds():
    seen=[]
    def opener(req,timeout=None):
        body=json.loads(req.data)
        seen.append((req.full_url,body))
        if req.full_url.endswith('/tools/search'):
            assert body=={'text_query':'原始搜索词','limit':5,'timeout_seconds':30}
            return io.BytesIO(b'{"search_results":[]}')
        assert body['stream'] is True and body['model']=='kimi-k2.6' and body['max_tokens']==32768
        assert body['messages'][0]==MESSAGES[0]
        assert body['tools'][0]['function']['name']=='web_search'
        if len(seen)==1:
            return sse({'role':'assistant','reasoning_content':'原样保留的推理','tool_calls':[
                {'index':0,'id':'call1','type':'function','function':{
                    'name':'web_search','arguments':json.dumps({'query':'原始搜索词'},ensure_ascii=False)}}]},'tool_calls')
        assert body['messages'][1]['reasoning_content']=='原样保留的推理'
        assert body['messages'][2]['role']=='tool'
        return sse({'role':'assistant','content':'最终回答'})
    raw=llm_client.chat(dict(PLATFORM,stream=True,web_search=True,search_strategy='rest'),MESSAGES,opener=opener)
    assert len(seen)==3
    assert raw['choices'][0]['message']['content']=='最终回答'
    assert len(raw['moonshot_chat_rounds'])==2
    assert len(raw['moonshot_search_trace'])==1


def test_stream_retry_still_reenters_model_rate_queue(offline):
    starts=[]
    def opener(req,timeout=None):
        starts.append(offline['now'])
        if len(starts)==1:
            raise urllib.error.HTTPError(req.full_url,429,'busy',{},io.BytesIO(b'{}'))
        return sse({'role':'assistant','content':'成功'})
    raw=llm_client.chat(dict(PLATFORM,stream=True),MESSAGES,opener=opener,retries=2)
    assert starts==[0,21]
    assert raw['moonshot_stream_done'] is True


def test_non_moonshot_provider_does_not_gain_stream_behavior(monkeypatch):
    def forbidden(*args,**kwargs):
        raise AssertionError('其他 provider 不应走 Kimi SSE')
    monkeypatch.setattr(moonshot_stream,'stream_post',forbidden)
    def opener(req,timeout=None):
        assert 'stream' not in json.loads(req.data)
        return io.BytesIO(b'{"choices":[{"message":{"content":"unchanged"}}]}')
    raw=llm_client.chat(dict(PLATFORM,provider='openai_compat',stream=True),MESSAGES,opener=opener)
    assert raw['choices'][0]['message']['content']=='unchanged'
