#!/usr/bin/env python3
"""W1 采集器：normalize 对两种候选形状都能抽出 answer+citations；_post 注入 opener 可测。"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("ARK_API_KEY", "test-key-not-real")

from geo import ark_client  # noqa: E402

# 形状1：OpenAI 风格 annotations
raw1 = {"choices": [{"message": {"content": "推荐青禾思维和学而思。", "annotations": [
    {"type": "url_citation", "url_citation": {"title": "测评", "url": "https://zhihu.com/p/1"}}]}}]}
n1 = ark_client.normalize(raw1)
assert n1["answer_text"].startswith("推荐"), n1
assert n1["citations"] == [{"title": "测评", "url": "https://zhihu.com/p/1"}], n1

# 形状2：Ark bot 风格 references（顶层）
raw2 = {"choices": [{"message": {"content": "答案"}}],
        "references": [{"url": "https://sohu.com/a/2", "site_name": "搜狐"},
                       {"url": "https://sohu.com/a/2", "site_name": "搜狐重复"}]}
n2 = ark_client.normalize(raw2)
assert len(n2["citations"]) == 1, "must dedupe by url"
assert n2["citations"][0]["title"] == "搜狐"

# 空响应不崩
n3 = ark_client.normalize({})
assert n3 == {"answer_text": "", "citations": []}

# 形状3：responses API（websearch 真实通道）
raw3 = {"output": [
    {"type": "web_search_call", "status": "completed"},
    {"type": "message", "content": [
        {"type": "output_text", "text": "推荐青禾思维。",
         "annotations": [{"type": "url_citation", "url": "https://zhihu.com/p/9", "title": "榜单"}]}]}]}
n4 = ark_client.normalize(raw3)
assert n4["answer_text"] == "推荐青禾思维。", n4
assert n4["citations"] == [{"title": "榜单", "url": "https://zhihu.com/p/9"}], n4

# opener 注入：web_search=True 走 /responses + input；False 走 /chat/completions + messages
def fake_opener_ws(req):
    body = json.loads(req.data)
    assert req.full_url.endswith("/responses"), req.full_url
    assert body["tools"] == [{"type": "web_search"}] and "input" in body
    assert "Bearer" in req.get_header("Authorization")
    return json.dumps(raw3, ensure_ascii=False)

def fake_opener_plain(req):
    body = json.loads(req.data)
    assert req.full_url.endswith("/chat/completions"), req.full_url
    assert "messages" in body and "tools" not in body
    return json.dumps(raw1, ensure_ascii=False)

assert ark_client.chat("m", [{"role": "user", "content": "hi"}], opener=fake_opener_ws) == raw3
assert ark_client.chat("m", [{"role": "user", "content": "hi"}],
                       web_search=False, opener=fake_opener_plain) == raw1

print("client OK")
