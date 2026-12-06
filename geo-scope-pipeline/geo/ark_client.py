"""火山方舟 Ark 客户端（零依赖）。

外部形态风险全部圈在本文件：下游只消费 normalize() 的输出
{"answer_text": str, "citations": [{"title": str, "url": str}]}。

通道（probe 实测，2026-07-25）：
- 纯对话       → POST /chat/completions（judge 评审用）
- websearch    → POST /responses + tools=[{"type":"web_search"}]
  （chat/completions 只认 function 工具，报 MissingParameter tools.function；
    responses 通道需在控制台开通「联网内容插件」，否则 ToolNotOpen）
"""
import json
import os
import time
import urllib.error
import urllib.request

BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"


def _api_key():
    key = os.environ.get("ARK_API_KEY", "")
    if not key:
        raise RuntimeError("缺少环境变量 ARK_API_KEY（火山方舟 API Key，见 README「配置密钥」）")
    return key


def _post(path, payload, timeout=120, retries=3, opener=None):
    # timeout 300→120（v2.4.1）：websearch 调用实测上限 ~60s；代理断流会把无为的
    # 等待放大成 timeout×retries 的全场停摆，120s 让挂死连接更快进入重试/落档。
    """POST JSON，指数退避重试。opener 可注入用于测试（callable(req)->bytes）。"""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    last_err = None
    for attempt in range(retries):
        req = urllib.request.Request(
            BASE_URL + path, data=body, method="POST",
            headers={"Authorization": f"Bearer {_api_key()}",
                     "Content-Type": "application/json"})
        try:
            if opener is not None:
                return json.loads(opener(req))
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")
            try:
                err = json.loads(detail).get("error", {})
            except Exception:
                err = {"message": detail[:500]}
            code = err.get("code", "")
            # 4xx 参数/权限类错误重试无意义，直接抛
            if e.code < 500 and code not in ("RateLimitExceeded", "ServerOverloaded"):
                raise RuntimeError(f"Ark {e.code} {code}: {err.get('message', '')[:300]}")
            last_err = RuntimeError(f"Ark {e.code} {code}")
        except (urllib.error.URLError, TimeoutError) as e:
            last_err = e
        time.sleep(2 ** attempt * 2)
    raise last_err


def _thinking(thinking):
    """方舟 thinking 参数：False/None＝关，True＝开，也可直接给 "enabled" / "disabled" / "auto"。"""
    if isinstance(thinking, str):
        return {"type": thinking}
    return {"type": "enabled" if thinking else "disabled"}


def chat(model, messages, web_search=True, thinking=False, opener=None):
    """一次对话调用，返回 provider 原始响应 dict。web_search 走 responses 通道。"""
    th = _thinking(thinking)
    # 开思考后单次明显变慢（联网+推理），沿用 120s 会把正常请求当超时重试
    timeout = 120 if th["type"] == "disabled" else 300
    if web_search:
        payload = {"model": model,
                   "input": messages,
                   "tools": [{"type": "web_search"}],
                   "thinking": th}
        return _post("/responses", payload, timeout=timeout, opener=opener)
    payload = {"model": model, "messages": messages, "thinking": th}
    return _post("/chat/completions", payload, timeout=timeout, opener=opener)


def _citations_from_annotations(annotations, citations):
    for ann in annotations or []:
        uc = ann.get("url_citation") or ann.get("citation") or (
            ann if ann.get("type") == "url_citation" else {})
        url = uc.get("url", "")
        if url:
            citations.append({"title": uc.get("title", ""), "url": url})


def normalize(raw):
    """从 provider 原始响应抽 answer_text + citations。形状适配只改这里。

    兼容三种形状：
    A. responses API：output=[{type:"message",content:[{type:"output_text",text,annotations}]}]
    B. chat/completions：choices[0].message.content (+ annotations)
    C. bot 风格顶层/消息级 references
    """
    answer_parts = []
    citations = []
    # A. responses API
    for item in raw.get("output") or []:
        if item.get("type") == "message":
            for part in item.get("content") or []:
                if part.get("type") in ("output_text", "text"):
                    answer_parts.append(part.get("text", ""))
                    _citations_from_annotations(part.get("annotations"), citations)
    if not answer_parts and raw.get("output_text"):
        answer_parts.append(raw["output_text"])
    # B. chat/completions
    choices = raw.get("choices") or []
    if not answer_parts and choices:
        msg = choices[0].get("message") or {}
        answer_parts.append(msg.get("content") or "")
        _citations_from_annotations(msg.get("annotations"), citations)
    # C. references（顶层或消息级）
    for ref in (raw.get("references") or
                (choices[0].get("message", {}).get("references") if choices else None) or []):
        url = ref.get("url") or ref.get("site_url") or ""
        if url:
            citations.append({"title": ref.get("title", ref.get("site_name", "")), "url": url})
    # 去重保序
    seen, deduped = set(), []
    for c in citations:
        if c["url"] not in seen:
            seen.add(c["url"])
            deduped.append(c)
    return {"answer_text": "".join(answer_parts), "citations": deduped}
