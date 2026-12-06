"""Kimi 模型/搜索独立排队；全程假 HTTP 与假时钟，不读真实密钥。"""
import io
import json
import sys
import threading
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from geo import llm_client

CHAT = 'https://api.moonshot.cn/v1/chat/completions'
SEARCH = 'https://api.moonshot.cn/v1/tools/search'
SEARCH_PRO = 'https://api.moonshot.cn/v1/tools/search_pro'
KEY = 'offline-test-only'


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        assert seconds >= 0
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture(autouse=True)
def isolated_limits(monkeypatch):
    monkeypatch.setattr(llm_client, '_MOONSHOT_LIMITERS', {})
    clock = FakeClock()
    monkeypatch.setattr(llm_client.time, 'monotonic', clock.monotonic)
    monkeypatch.setattr(llm_client.time, 'sleep', clock.sleep)
    return clock


def response(body=None):
    return io.BytesIO(json.dumps(body or {'ok': True}).encode())


def request(url, opener, **kw):
    return llm_client._moonshot_request(url, {}, KEY, min_interval=21,
                                       opener=opener, **kw)


def test_model_and_search_do_not_consume_each_others_quota(isolated_limits):
    clock, starts = isolated_limits, []

    def opener(req, timeout=None):
        starts.append((req.full_url, clock.now))
        return response()

    request(CHAT, opener)
    request(SEARCH, opener)
    request(SEARCH_PRO, opener)
    request(SEARCH, opener)
    request(CHAT, opener)
    assert starts == [(CHAT, 0), (SEARCH, 0), (SEARCH_PRO, 0), (SEARCH, 1.1), (CHAT, 21)]
    assert KEY not in repr(llm_client._MOONSHOT_LIMITERS)


def test_search_and_search_pro_have_independent_buckets(isolated_limits):
    clock, starts = isolated_limits, []

    def opener(req, timeout=None):
        starts.append((req.full_url, clock.now))
        return response()

    request(SEARCH, opener, min_search_interval=5)
    request(SEARCH_PRO, opener, min_search_interval=5)
    request(SEARCH, opener, min_search_interval=5)
    request(SEARCH_PRO, opener, min_search_interval=5)
    assert starts == [(SEARCH, 0), (SEARCH_PRO, 0), (SEARCH, 5), (SEARCH_PRO, 5)]


@pytest.mark.parametrize('url,interval', [(CHAT, 21), (SEARCH, 5)])
def test_each_retry_goes_through_its_limiter(isolated_limits, url, interval):
    clock, starts = isolated_limits, []

    def opener(req, timeout=None):
        starts.append(clock.now)
        if len(starts) == 1:
            raise urllib.error.HTTPError(url, 429, 'busy', {}, io.BytesIO(b'{}'))
        return response()

    assert request(url, opener, retries=2, min_search_interval=5) == {'ok': True}
    assert starts == [0, interval], '内部重试不能绕过队列直接请求'


def test_nonretryable_error_releases_the_model_slot(isolated_limits):
    def bad(req, timeout=None):
        raise urllib.error.HTTPError(CHAT, 401, 'invalid', {}, io.BytesIO(b'{}'))

    with pytest.raises(RuntimeError, match='401'):
        request(CHAT, bad)
    assert request(CHAT, lambda *a, **kw: response()) == {'ok': True}
    assert isolated_limits.now == 21


def test_model_interval_is_not_clamped_below_configuration(isolated_limits):
    starts = []

    def opener(req, timeout=None):
        starts.append(isolated_limits.now)
        return response()

    for _ in range(2):
        llm_client._moonshot_request(CHAT, {}, KEY, min_interval=75, opener=opener)
    assert starts == [0, 75]


def test_model_slot_covers_response_read_and_does_not_block_search():
    reading = threading.Event()
    release = threading.Event()
    second_started = threading.Event()
    count_lock = threading.Lock()
    opened = 0

    class SlowResponse(io.BytesIO):
        def read(self, *args):
            reading.set()
            assert release.wait(2), 'test must release the first response'
            return super().read(*args)

    def chat_opener(req, timeout=None):
        nonlocal opened
        with count_lock:
            opened += 1
            number = opened
        if number == 1:
            return SlowResponse(b'{"ok": true}')
        second_started.set()
        return response()

    with ThreadPoolExecutor(max_workers=3) as pool:
        first = pool.submit(request, CHAT, chat_opener)
        assert reading.wait(2)
        second = pool.submit(request, CHAT, chat_opener)
        try:
            # Search completes while the first model response remains in flight.
            search = pool.submit(request, SEARCH, lambda *a, **kw: response())
            assert search.result(timeout=2) == {'ok': True}
            assert not second_started.is_set(), '同密钥第二个模型请求不应进入网络'
        finally:
            release.set()
        assert first.result(timeout=2) == {'ok': True}
        assert second.result(timeout=2) == {'ok': True}
        assert opened == 2


def test_configured_model_concurrency_allows_four_but_not_five():
    opened = 0
    lock = threading.Lock()
    four_started = threading.Event()
    release = threading.Event()

    class BlockedResponse(io.BytesIO):
        def read(self, *args):
            assert release.wait(2)
            return super().read(*args)

    def opener(req, timeout=None):
        nonlocal opened
        with lock:
            opened += 1
            if opened == 4:
                four_started.set()
        return BlockedResponse(b'{"ok":true}')

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(request, CHAT, opener, max_inflight=4) for _ in range(6)]
        try:
            assert four_started.wait(2), '可配并发4不能仍被强制串行'
            with lock:
                assert opened == 4, '第五个请求应等待一个在途请求完成'
        finally:
            release.set()
        assert all(f.result(timeout=2) == {'ok':True} for f in futures)


def test_max_inflight_configuration_reaches_both_moonshot_routes(monkeypatch):
    monkeypatch.setenv('OFFLINE_KIMI_LIMITS', KEY)
    received = []

    def fake_request(url, body, key, min_interval=0, **kw):
        received.append(kw['max_inflight'])
        return {'choices':[{'finish_reason':'stop','message':{'content':'完成'}}]}

    monkeypatch.setattr(llm_client, '_moonshot_request', fake_request)
    base = {'provider':'moonshot','tag':'kimi','model':'unchanged',
            'base_url':'https://api.moonshot.cn/v1','api_key_env':'OFFLINE_KIMI_LIMITS',
            'min_request_interval':.7,'max_inflight':4,'search_strategy':'rest'}
    for web in (False, True):
        llm_client.chat(dict(base,web_search=web),[{'role':'user','content':'原题'}])
    assert received == [4,4]


def test_rest_route_uses_configured_search_interval(monkeypatch, isolated_limits):
    monkeypatch.setenv('OFFLINE_KIMI_LIMITS', KEY)
    platform = {'tag':'kimi', 'provider':'moonshot', 'model':'unchanged-model',
                'base_url':'https://api.moonshot.cn/v1', 'api_key_env':'OFFLINE_KIMI_LIMITS',
                'web_search':True, 'search_strategy':'rest',
                'min_request_interval':21, 'min_search_interval':3.5, 'max_tokens':32768}
    calls = []

    def opener(req, timeout=None):
        body = json.loads(req.data)
        calls.append((req.full_url, isolated_limits.now, body))
        if req.full_url == SEARCH:
            return response({'search_results':[]})
        if len(calls) == 1:
            return response({'choices':[{'finish_reason':'tool_calls', 'message':{
                'role':'assistant', 'content':'', 'reasoning_content':'原样保留',
                'tool_calls':[{'id':f'q{i}', 'type':'function', 'function':{
                    'name':'web_search','arguments':json.dumps({'query':str(i)})}} for i in range(2)]}}]})
        return response({'choices':[{'finish_reason':'stop','message':{'content':'完成'}}]})

    raw = llm_client.chat(platform,[{'role':'user','content':'原题'}],opener=opener)
    assert [(url, ts) for url, ts, _ in calls] == [(CHAT,0),(SEARCH,0),(SEARCH,3.5),(CHAT,21)]
    assert all(body['model']=='unchanged-model' and body['max_tokens']==32768
               for url, _, body in calls if url==CHAT)
    assert raw['choices'][0]['message']['content']=='完成'
    assert len(raw['moonshot_search_trace'])==2
