import io
import json
import socket
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from geo.moonshot_stream import (decode_openai_sse, stream_post, StreamProtocolError,
                                StreamDeadlineError, StreamRepetitionError)


def frame(delta=None, finish=None, **extra):
    return {'id': 'cmpl-1', 'model': 'kimi-test', 'created': 123,
            'choices': [{'index': 0, 'delta': delta or {}, 'finish_reason': finish}], **extra}


def sse(events, done=True):
    return (''.join('data: '+json.dumps(e,ensure_ascii=False)+'\n\n' for e in events)
            + ('data: [DONE]\n\n' if done else '')).encode()


def test_text_reasoning_usage_and_evidence():
    events=[frame({'role':'assistant','reasoning_content':'思考'}),
            frame({'reasoning_content':'中','content':'你好'}), frame({'content':'世界'},'stop'),
            {'id':'cmpl-1','model':'kimi-test','created':123,'choices':[], 'usage':{'total_tokens':12}}]
    r=decode_openai_sse(sse(events))
    assert r['choices'][0]['message']=={'role':'assistant','content':'你好世界','reasoning_content':'思考中'}
    assert r['choices'][0]['finish_reason']=='stop'
    assert r['usage']=={'total_tokens':12}
    assert r['moonshot_stream_events']==events and r['moonshot_stream_done']


def test_multiple_interleaved_tool_deltas():
    events=[frame({'content':'查询中','tool_calls':[{'index':0,'id':'call_','type':'function','function':{'name':'web_','arguments':'{"q"'}}]}),
            frame({'tool_calls':[{'index':1,'id':'call_B','function':{'name':'search','arguments':'{"q":"二"}'}},
                                 {'index':0,'id':'A','function':{'name':'search','arguments':':"一"}'}}]}),
            frame({},'tool_calls')]
    r=decode_openai_sse(sse(events))['choices'][0]
    assert r['message']['content']=='查询中'
    assert r['message']['tool_calls']==[
        {'id':'call_A','type':'function','function':{'name':'web_search','arguments':'{"q":"一"}'}},
        {'id':'call_B','type':'function','function':{'name':'search','arguments':'{"q":"二"}'}}]


@pytest.mark.parametrize('events,done',[
    ([frame({'content':'部分'})],False),
    ([frame({'content':'部分'},'stop')],False),
    ([frame({'content':'部分'})],True),
    ([frame({'content':'部分'},'length')],True),
    ([frame({},'tool_calls')],True),
    ([frame({'reasoning_content':'只有推理'},'stop')],True),
    ([frame({'tool_calls':[{'index':0,'id':'x','function':{'name':'search','arguments':'{'}}]},'tool_calls')],True),
    ([frame({'tool_calls':[{'index':1,'id':'x','function':{'name':'search','arguments':'{}'}}]},'tool_calls')],True),
    ([{'error':{'message':'bad'}}],True),
    ([frame({'content':'好'},'stop'),frame({'content':'额外'})],True),
])
def test_partial_or_invalid_stream_rejected(events,done):
    with pytest.raises(StreamProtocolError) as err:
        decode_openai_sse(sse(events,done))
    assert isinstance(err.value.partial_events,list)


def test_sse_multiline_crlf_comments():
    event=json.dumps(frame({'content':'好'},'stop'),indent=1)
    payload=': ping\r\nevent: message\r\n'+''.join('data: '+line+'\r\n' for line in event.splitlines())+'\r\ndata: [DONE]\r\n\r\n'
    assert decode_openai_sse(payload)['choices'][0]['message']['content']=='好'


def test_transport_only_adds_stream_and_uses_context_opener():
    calls=[]
    payload={'model':'kimi-test','messages':[{'role':'user','content':'原题'}],
             'tools':[{'type':'function'}],'tool_choice':'none','max_tokens':32768}
    @contextmanager
    def opener(req,timeout=None):
        calls.append((req.full_url,json.loads(req.data),timeout))
        yield io.BytesIO(sse([frame({'content':'答复'},'stop')]))
    stream_post('https://example.test/v1/chat/completions',payload,'not-a-real-key',opener=opener,retries=1)
    assert calls[0][1]==dict(payload,stream=True)
    assert 'stream' not in payload


def test_search_transport_is_unchanged_json():
    payload={'text_query':'原查询','limit':5}
    @contextmanager
    def opener(req,timeout=None):
        assert json.loads(req.data)==payload
        yield io.BytesIO(b'{"search_results": []}')
    assert stream_post('https://example.test/v1/tools/search',payload,'test',opener=opener)=={'search_results':[]}


def test_partial_output_is_not_blindly_retried():
    starts=[]
    @contextmanager
    def opener(req,timeout=None):
        starts.append(1)
        yield io.BytesIO(sse([frame({'content':'半答'},'stop')],done=len(starts)>1))
    with pytest.raises(StreamProtocolError):
        stream_post('https://example.test/v1/chat/completions',{},'test',opener=opener,retries=2)
    assert len(starts)==1


def test_error_data_after_done_is_rejected():
    with pytest.raises(StreamProtocolError):
        decode_openai_sse(sse([frame({'content':'好'},'stop')])+b'data: {"error":"late"}\n\n')


def test_existing_moonshot_queue_tool_loop_and_normalize_are_compatible():
    from geo import llm_client
    chat_calls=[]
    @contextmanager
    def opener(req,timeout=None):
        payload=json.loads(req.data)
        if req.full_url.endswith('/tools/search'):
            assert 'stream' not in payload
            yield io.BytesIO(b'{"search_results":[{"title":"evidence","url":"https://example.test/e"}]}')
            return
        chat_calls.append(payload)
        assert payload['stream'] is True
        if len(chat_calls)==1:
            result=sse([frame({'reasoning_content':'保留原推理','tool_calls':[{'index':0,'id':'c1','type':'function','function':{'name':'web_search','arguments':'{"query":"测试"}'}}]},'tool_calls')])
        else:
            assert payload['messages'][1]['reasoning_content']=='保留原推理'
            assert payload['messages'][1]['tool_calls'][0]['id']=='c1'
            assert payload['messages'][2]['role']=='tool'
            assert payload['messages'][2]['tool_call_id']=='c1'
            result=sse([frame({'content':'实际答复'},'stop')])
        yield io.BytesIO(result)
    with patch.object(llm_client,'_post',stream_post):
        result=llm_client._moonshot_rest_rounds('https://example.test/v1/chat/completions',
            'https://example.test/v1/tools/search',
            {'model':'kimi-test','messages':[{'role':'user','content':'原题'}],'max_tokens':32768},
            'synthetic-test-key', min_interval=0,min_search_interval=0,max_inflight=1,
            opener=opener,retries=1)
    assert len(result['moonshot_search_trace'])==1 and len(result['moonshot_chat_rounds'])==2
    assert llm_client.normalize(result,{'provider':'moonshot'})['answer_text']=='实际答复'


@pytest.mark.parametrize('blank_after_done',[True,False])
def test_transport_stops_at_done_without_waiting_for_eof(blank_after_done):
    class KeepAlive:
        def __init__(self):
            data=sse([frame({'content':'完整答复'},'stop')])
            if not blank_after_done:data=data[:-1]
            self.lines=iter(data.splitlines(keepends=True))
        def readline(self):
            try:return next(self.lines)
            except StopIteration:raise AssertionError('Must not wait for HTTP EOF after [DONE]')
    @contextmanager
    def opener(req,timeout=None):yield KeepAlive()
    r=stream_post('https://example.test/v1/chat/completions',{},'test',opener=opener,retries=1)
    assert r['choices'][0]['message']['content']=='完整答复'


def test_connection_loss_keeps_received_events_but_rejects_answer():
    class Broken:
        def __init__(self):self.lines=iter(sse([frame({'content':'部分内容'})],done=False).splitlines(keepends=True))
        def readline(self):
            try:return next(self.lines)
            except StopIteration:raise TimeoutError('read timed out')
    @contextmanager
    def opener(req,timeout=None):yield Broken()
    with pytest.raises(StreamProtocolError) as err:
        stream_post('https://example.test/v1/chat/completions',{},'test',opener=opener,retries=1)
    assert err.value.partial_events[0]['choices'][0]['delta']['content']=='部分内容'


def test_continuously_active_stream_stops_at_total_deadline(monkeypatch):
    from geo import moonshot_stream
    clock = {'now': 0.0}
    monkeypatch.setattr(moonshot_stream.time, 'monotonic', lambda: clock['now'])
    class Endless:
        def read1(self, size):
            clock['now'] += .1
            return sse([frame({'content': '正常但不断生成的文本。'})], done=False)
    closed = []
    @contextmanager
    def opener(req, timeout=None):
        assert timeout <= .25
        try: yield Endless()
        finally: closed.append(True)
    with pytest.raises(StreamDeadlineError) as err:
        stream_post('https://example.test/v1/chat/completions', {}, 'test',
                    opener=opener, total_timeout=.25, retries=3)
    assert len(err.value.partial_events) == 2
    assert clock['now'] < .4 and closed == [True]


@pytest.mark.parametrize('streaming', [True, False])
def test_idle_socket_is_interrupted_at_wall_clock_deadline(streaming):
    reader, writer = socket.socketpair()
    closed = []
    @contextmanager
    def opener(req, timeout=None):
        # A real blocking socket proves that the deadline interrupts recv;
        # returning a synthetic response would only test post-read checks.
        file = reader.makefile('rb')
        writer.sendall(sse([frame({'content': 'partial'})], done=False)
                       if streaming else b'{"search_results": [')
        try: yield file
        finally:
            file.close(); reader.close(); writer.close(); closed.append(True)
    started = time.monotonic()
    url = 'https://example.test/v1/' + ('chat/completions' if streaming else 'tools/search')
    with pytest.raises(StreamDeadlineError) as err:
        stream_post(url, {}, 'test', opener=opener, timeout=10,
                    total_timeout=.15, retries=3)
    assert .10 <= time.monotonic() - started < 1.0
    assert closed == [True] and reader.fileno() == -1 and writer.fileno() == -1
    if streaming: assert err.value.partial_events


def test_opener_elapsed_time_uses_budget_and_closes_response(monkeypatch):
    from geo import moonshot_stream
    clock = {'now': 0.0}
    monkeypatch.setattr(moonshot_stream.time, 'monotonic', lambda: clock['now'])
    closed = []
    @contextmanager
    def opener(req, timeout=None):
        assert timeout == .2
        clock['now'] = .25
        try: yield io.BytesIO(sse([frame({'content': 'late'}, 'stop')]))
        finally: closed.append(True)
    with pytest.raises(StreamDeadlineError):
        stream_post('https://example.test/v1/chat/completions', {}, 'test',
                    opener=opener, deadline=.2, retries=2)
    assert closed == [True]


@pytest.mark.parametrize('content', ['\ufe0f' * 40, '搜' * 40,
    ('让我再搜索一下公开案例。这里还需要补充相关资料。' * 12)])
def test_repeated_answer_is_stopped_during_stream_and_not_retried(content):
    attempts = []
    class Stream:
        def __init__(self): self.parts = iter([sse([frame({'content': content})], done=False)])
        def read1(self, size):
            try: return next(self.parts)
            except StopIteration: raise AssertionError('Loop must stop before the next read')
    @contextmanager
    def opener(req, timeout=None):
        attempts.append(True)
        yield Stream()
    with pytest.raises(StreamRepetitionError) as err:
        stream_post('https://example.test/v1/chat/completions', {}, 'test',
                    opener=opener, retries=3)
    assert attempts == [True] and err.value.partial_events[0]['choices'][0]['delta']['content'] == content


def test_reasoning_tools_markdown_and_short_answers_are_not_loop_errors():
    examples = [
        [frame({'reasoning_content': '让我再搜索一下。' * 30,
                'content': '资料不足，无法确认。'}, 'stop')],
        [frame({'content': '| 场景 | 方案 |\n|' + '-' * 160 + '|\n| 客服 | 产品A |'}, 'stop')],
        [frame({'content': '让我再搜索一下。\n已有资料显示，产品A提供企业知识库功能。'}, 'stop')],
        [frame({'tool_calls': [{'index': 0, 'id': 'c1', 'type': 'function', 'function': {
            'name': 'web_search', 'arguments': '{"query":"让我再搜索一下。"}'}}]}, 'tool_calls')],
    ]
    for events in examples:
        @contextmanager
        def opener(req, timeout=None): yield io.BytesIO(sse(events))
        result = stream_post('https://example.test/v1/chat/completions', {}, 'test',
                             opener=opener, retries=1)
        assert result['moonshot_stream_done']


def test_retry_backoff_respects_remaining_total_budget():
    calls = []
    def opener(req, timeout=None):
        calls.append(timeout)
        import urllib.error
        raise urllib.error.HTTPError(req.full_url, 429, 'busy', {}, io.BytesIO(b'{}'))
    with patch('geo.moonshot_stream.time.sleep') as sleep:
        with pytest.raises(StreamDeadlineError):
            stream_post('https://example.test/v1/chat/completions', {}, 'test',
                        opener=opener, total_timeout=.2, retries=3)
    assert len(calls) == 1
    sleep.assert_not_called()
