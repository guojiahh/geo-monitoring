"""Bounded whole-question retry decisions; independent of GEO scoring.

An attempt uses the provider's unchanged, already bounded transport/tool budget.
The new policy allows at most one additional whole-question attempt. It never
selects a response based on brand mentions, sentiment or source count.
"""
from dataclasses import dataclass
import errno
import http.client
import json
import math
import re
import urllib.error

from .response_quality import AnswerQualityError
from .moonshot_stream import StreamProtocolError


RETRYABLE_QUALITY = frozenset({
    'empty_answer', 'tool_protocol_in_answer', 'excessive_variation_selectors',
    'repeated_character_loop', 'repeated_process_planning',
    'search_plan_without_final_answer', 'incomplete_response',
    'truncated_response', 'unfinished_tool_call', 'unresolved_tool_calls',
    'incomplete_stream',
})
_STATUS = re.compile(r'\b(?:HTTP|Ark)\s+(\d{3})\b', re.I)
_FATAL = re.compile(
    r'insufficient[\s_.-]*(?:quota|balance|funds)|payment[\s_.-]*required|'
    r'account[\s_.-]*(?:overdue|disabled|suspended)|arrear|余额不足|欠费|'
    r'(?:模型|model).{0,60}(?:不存在|无权限|未开通|not[\s_.-]*found|retired|deprecated)|'
    r'invalid[\s_.-]*(?:api[\s_.-]*key|authentication|parameter)|'
    r'unauthorized|authentication[\s_.-]*(?:failed|error)|permission[\s_.-]*denied|'
    r'缺少环境变量|环境变量.{0,80}未设置|缺 base_url', re.I)
_NETWORK_TEXT = re.compile(
    r'timed?\s*out|connection\s+(?:reset|aborted|refused|closed)|'
    r'remote\s+end\s+closed|broken\s+pipe|network\s+is\s+unreachable|'
    r'temporary\s+failure\s+in\s+name\s+resolution|'
    r'单题总时限|剩余时限不足|超过单题总时限|wall.clock\s+deadline', re.I)
_KIMI_PROTOCOL = (
    'Kimi 输出达到 token 上限，回答不完整',
    'Kimi 最终答复未通过质量检查:',
    'Kimi 返回未注册或缺少 ID 的工具调用',
    'Kimi 搜索参数缺少查询词',
    'Kimi 搜索响应缺少 search_results',
    'Kimi 未在搜索轮数上限内返回最终回答',
    '接口未返回 JSON 或可解析的 SSE 数据',
)
_NETWORK_ERRNOS = {errno.ECONNRESET, errno.ECONNABORTED, errno.ECONNREFUSED,
                   errno.ETIMEDOUT, errno.EPIPE, errno.ENETUNREACH, errno.EHOSTUNREACH}


@dataclass(frozen=True)
class RetryDecision:
    retryable: bool
    reason: str


def policy(config):
    attempts = config.get('collect_attempts', 1)
    if type(attempts) is not int or attempts not in (1, 2):
        raise ValueError('collect_attempts must be 1 or 2 (initial attempt plus at most one retry)')
    delay = config.get('collect_retry_backoff_seconds', 2)
    if isinstance(delay, bool) or not isinstance(delay, (int, float)) or not math.isfinite(delay) or not 0 <= delay <= 30:
        raise ValueError('collect_retry_backoff_seconds must be finite and between 0 and 30')
    return attempts, float(delay)


def classify(exc):
    """Conservative allow-list; known permanent errors win over wrappers.

    Clients sometimes replace typed HTTP/connection exceptions with RuntimeError.
    Inspect their exception chain and the narrow message formats emitted by our
    clients. Unknown errors stop rather than being silently retried.
    """
    chain, seen = [], set()
    current = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        chain.append(current)
        current = current.__cause__ or current.__context__
    messages = [str(item) for item in chain]
    statuses = set()
    for item, message in zip(chain, messages):
        if isinstance(item, urllib.error.HTTPError):
            statuses.add(item.code)
        statuses.update(int(match) for match in _STATUS.findall(message))
    if _FATAL.search('\n'.join(messages)) or any(400 <= code < 500 and code not in (408, 429) for code in statuses):
        return RetryDecision(False, 'permanent_provider_error')
    for item in chain:
        if isinstance(item, AnswerQualityError):
            issues = set(item.issues)
            if issues and issues <= RETRYABLE_QUALITY:
                return RetryDecision(True, 'invalid_final_answer')
            return RetryDecision(False, 'invalid_cache_or_unknown_quality_issue')
    if any(code in (408, 429) or 500 <= code <= 599 for code in statuses):
        return RetryDecision(True, 'transient_http_error')
    for item in chain:
        if isinstance(item, (TimeoutError, ConnectionError, http.client.IncompleteRead,
                             http.client.RemoteDisconnected)):
            return RetryDecision(True, 'transient_connection_error')
        if isinstance(item, OSError) and item.errno in _NETWORK_ERRNOS:
            return RetryDecision(True, 'transient_connection_error')
        if isinstance(item, StreamProtocolError):
            return RetryDecision(True, 'incomplete_or_invalid_stream')
        if isinstance(item, (json.JSONDecodeError, UnicodeDecodeError)):
            return RetryDecision(True, 'invalid_provider_payload')
    if any(_NETWORK_TEXT.search(message) for message in messages):
        return RetryDecision(True, 'wrapped_transient_connection_error')
    if any(any(message.startswith(prefix) for prefix in _KIMI_PROTOCOL) for message in messages):
        return RetryDecision(True, 'invalid_provider_payload')
    return RetryDecision(False, 'unknown_error_requires_review')
