#!/usr/bin/env python3
"""v2.7 多模型商客户端：provider 路由/请求形状/zhipu websearch 工具注入/
normalize 契约归一/重试策略——全程注入 opener，零网络。"""
import io
import json
import sys
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import os  # noqa: E402

os.environ.setdefault("TESTKEY_ENV", "sk-test-123")

from geo import ark_client, llm_client  # noqa: E402


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


calls = []


def fake_opener(req, timeout=None):
    calls.append({"url": req.full_url, "body": json.loads(req.data.decode()),
                  "auth": req.headers.get("Authorization")})
    return FakeResp(json.dumps({
        "choices": [{"message": {"content": "OK啦"}}],
        "web_search": [{"title": "某测评", "link": "https://x.com/a"}],
    }).encode())


P_OPENAI = {"tag": "gpt", "provider": "openai_compat", "model": "gpt-5.5",
            "base_url": "https://api.example.com/v1", "api_key_env": "TESTKEY_ENV",
            "web_search": False}
P_ZHIPU = {"tag": "glm", "provider": "zhipu", "model": "glm-5",
           "base_url": "https://open.bigmodel.cn/api/paas/v4",
           "api_key_env": "TESTKEY_ENV", "web_search": True}

# 1) openai_compat：URL/鉴权/请求体正确，无 websearch 时不注入 tools
raw = llm_client.chat(P_OPENAI, [{"role": "user", "content": "hi"}], opener=fake_opener)
c = calls[-1]
assert c["url"] == "https://api.example.com/v1/chat/completions"
assert c["auth"] == "Bearer sk-test-123"
assert c["body"]["model"] == "gpt-5.5" and "tools" not in c["body"]

# 2) zhipu + web_search=True：注入智谱原生 web_search 工具
llm_client.chat(P_ZHIPU, [{"role": "user", "content": "hi"}], opener=fake_opener)
tools = calls[-1]["body"]["tools"]
assert tools[0]["type"] == "web_search" and tools[0]["web_search"]["enable"] is True
# web_search=False 不注入
llm_client.chat(dict(P_ZHIPU, web_search=False), [{"role": "user", "content": "hi"}], opener=fake_opener)
assert "tools" not in calls[-1]["body"]

# 3) normalize：openai 形状 → 文本+（zhipu）引用归一；契约字段与 ark 一致
n = llm_client.normalize(raw, P_ZHIPU)
assert n["answer_text"] == "OK啦"
assert n["citations"] == [{"title": "某测评", "url": "https://x.com/a"}]
n2 = llm_client.normalize({"choices": [{"message": {"content": "纯文本"}}]}, P_OPENAI)
assert n2 == {"answer_text": "纯文本", "citations": []}
assert llm_client.normalize(None, P_OPENAI)["answer_text"] == ""

# 4) ark provider 委托 ark_client（形状契约不变）
called = {}
_orig = ark_client.chat
ark_client.chat = lambda m, msgs, web_search=True, thinking=False, opener=None: called.update(
    model=m, ws=web_search, thinking=thinking) or {"choices": []}
try:
    llm_client.chat({"provider": "ark", "model": "doubao-x", "web_search": False}, [])
    assert called == {"model": "doubao-x", "ws": False, "thinking": False}
finally:
    ark_client.chat = _orig

# 5) 重试策略：403 类立刻抛（不空转），5xx 重试
def opener_403(req, timeout=None):
    raise urllib.error.HTTPError(req.full_url, 403, "denied", {}, io.BytesIO(b'{"error":"x"}'))

try:
    llm_client._post("https://x/chat/completions", {}, "k", retries=3, opener=opener_403)
    raise AssertionError("403 应立刻抛")
except RuntimeError as e:
    assert "403" in str(e)

n500 = {"n": 0}
def opener_500(req, timeout=None):
    n500["n"] += 1
    raise urllib.error.HTTPError(req.full_url, 500, "boom", {}, io.BytesIO(b""))

try:
    llm_client._post("https://x/chat/completions", {}, "k", retries=2, opener=opener_500)
    raise AssertionError("应抛")
except RuntimeError:
    assert n500["n"] == 2, "5xx 必须重试"

# 6) 缺密钥环境变量：报错信息指向注册表
try:
    llm_client.chat({"provider": "openai_compat", "model": "m", "base_url": "https://x",
                     "api_key_env": "NO_SUCH_ENV_VAR"}, [])
    raise AssertionError("应抛")
except RuntimeError as e:
    assert "NO_SUCH_ENV_VAR" in str(e)

print("llm_client v2.7 OK")

# ── Perplexity 引用归一化（v3.7）：检索型引擎每答必带引源，不接这段就全丢了 ──
_PLAT = {"tag": "perplexity", "provider": "openai_compat", "model": "sonar"}
_RAW = {
    "choices": [{"message": {"content": "答案正文"}}],
    "search_results": [{"title": "标题A", "url": "https://a.example/1", "date": "2026-07"},
                       {"title": "标题B", "url": "https://b.example/2"}],
    "citations": ["https://a.example/1", "https://c.example/3"],   # 与上面有重叠
}
_n = llm_client.normalize(_RAW, _PLAT)
assert _n["answer_text"] == "答案正文"
_urls = [c["url"] for c in _n["citations"]]
assert _urls == ["https://a.example/1", "https://b.example/2", "https://c.example/3"], _urls
assert _n["citations"][0]["title"] == "标题A" and _n["citations"][2]["title"] == ""
# 无引用字段时不炸、不凭空造
assert llm_client.normalize({"choices": [{"message": {"content": "x"}}]}, _PLAT)["citations"] == []
print("perplexity citations OK")

# ── 原厂接入 v4.2（2026-08-05）：moonshot 两轮协议 + dashscope 联网开关 ──
P_KIMI = {"tag": "kimi", "provider": "moonshot", "model": "kimi-k3",
          "base_url": "https://api.moonshot.cn/v1", "api_key_env": "TESTKEY_ENV",
          "web_search": True, "max_tokens": 16384}
P_QWEN = {"tag": "qwen", "provider": "dashscope", "model": "qwen3.8-max",
          "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
          "api_key_env": "TESTKEY_ENV", "web_search": True}

# dashscope：联网走顶层 enable_search，不是 tools（写错就是静默不搜）
calls.clear()
llm_client.chat(P_QWEN, [{"role": "user", "content": "hi"}], opener=fake_opener)
_b = calls[-1]["body"]
assert _b["enable_search"] is True and _b["search_options"]["forced_search"] is True
assert "tools" not in _b
llm_client.chat(dict(P_QWEN, web_search=False), [{"role": "user", "content": "hi"}],
                opener=fake_opener)
assert "enable_search" not in calls[-1]["body"]

# moonshot：首轮 finish_reason=tool_calls 时必须回填再发一轮，且 type 要改成
# "function"——照抄 builtin_function 会被官方判 tokenization failed（实测踩过）
_rounds = []


def kimi_opener(req, timeout=None):
    body = json.loads(req.data.decode())
    _rounds.append(body)
    if len(_rounds) == 1:
        return FakeResp(json.dumps({"choices": [{
            "finish_reason": "tool_calls",
            "message": {"role": "assistant", "content": None, "tool_calls": [
                {"id": "t-1", "type": "builtin_function",
                 "function": {"name": "$web_search", "arguments": "{\"search_id\":\"x\"}"}}]}}]}).encode())
    return FakeResp(json.dumps({"choices": [{
        "finish_reason": "stop", "message": {"content": "搜完了的正文"}}]}).encode())


_raw = llm_client.chat(P_KIMI, [{"role": "user", "content": "hi"}], opener=kimi_opener)
assert len(_rounds) == 2, f"应发两轮，实际 {len(_rounds)}"
assert _rounds[0]["tools"][0]["function"]["name"] == "$web_search"
_msgs = _rounds[1]["messages"]
assert _msgs[1]["tool_calls"][0]["type"] == "function", "回填必须把 type 改回 function"
assert _msgs[2] == {"role": "tool", "tool_call_id": "t-1", "name": "$web_search",
                    "content": "{\"search_id\":\"x\"}"}
assert llm_client.normalize(_raw, P_KIMI)["answer_text"] == "搜完了的正文"

# 不联网时退化成单轮普通请求
_rounds.clear()
llm_client.chat(dict(P_KIMI, web_search=False), [{"role": "user", "content": "hi"}],
                opener=fake_opener)
assert "tools" not in calls[-1]["body"]

# 死循环兜底：模型一直要搜也不能无限发
_loop = []


def loop_opener(req, timeout=None):
    _loop.append(1)
    return FakeResp(json.dumps({"choices": [{
        "finish_reason": "tool_calls",
        "message": {"role": "assistant", "content": None, "tool_calls": [
            {"id": "t", "type": "builtin_function",
             "function": {"name": "$web_search", "arguments": "{}"}}]}}]}).encode())


llm_client.chat(P_KIMI, [{"role": "user", "content": "hi"}], opener=loop_opener)
assert len(_loop) == llm_client.MOONSHOT_MAX_ROUNDS, len(_loop)
print("原厂接入 moonshot/dashscope OK")
