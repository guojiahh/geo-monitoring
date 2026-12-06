"""Optional Kimi SSE transport; no model/prompt/tool-budget changes.

Not enabled by import. A caller may route only Kimi /chat/completions through
stream_post; the existing queued opener continues to own account rate limits.
Official guidance: https://www.kimi.ai/help/kimi-api/api-troubleshooting
Tool delta reference: https://huggingface.co/moonshotai/Kimi-K2-Instruct/blob/main/docs/tool_call_guidance.md
"""
import json
import re
import socket
import threading
import time
from contextlib import contextmanager
import urllib.error
import urllib.parse
import urllib.request


class StreamProtocolError(RuntimeError):
    """A partial stream is evidence, never an accepted answer."""
    def __init__(self, message, events=()):
        super().__init__(message)
        self.partial_events = list(events)


class StreamDeadlineError(StreamProtocolError, TimeoutError):
    """The complete request budget expired, even if tokens kept arriving."""


class StreamRepetitionError(StreamProtocolError):
    """An obvious output loop was stopped before consuming the token budget."""


_REPEATED_CHAR = re.compile(r'([\u4e00-\u9fff\ufe00-\ufe0f])\1{31,}|([A-Za-z0-9])\2{127,}')
_SEARCH_PLAN = re.compile(
    r'让我(?:再|继续|最后)?(?:搜索|检索|查询|查一下)|'
    r'我需要(?:再|继续)?(?:搜索|检索)|'
    r'我(?:将|会)(?:继续|再)?(?:搜索|检索)')


def _loop_reason(content):
    """Only inspect emitted answer text, never reasoning or tool arguments.

    These conservative thresholds catch the recorded degenerations. They do
    not reject a brief search preamble, a short answer, or Markdown separators.
    Full final-answer quality validation belongs at the collection boundary.
    """
    tail = content[-12000:]
    if _REPEATED_CHAR.search(tail):
        return 'excessive repeated answer characters'
    if len(tail) >= 256 and len(_SEARCH_PLAN.findall(tail)) >= 8:
        return 'repeated search plans in answer content'
    return None


def decode_openai_sse(data):
    """Merge complete OpenAI-style SSE, preserving Kimi reasoning and tools.

    Requires [DONE] and a valid finish reason for each completion choice.
    Transport truncation, token truncation and incomplete tool JSON are errors.
    """
    text = data.decode('utf-8-sig') if isinstance(data, bytes) else data
    if not isinstance(text, str):
        raise StreamProtocolError('SSE response must be UTF-8 text')
    events, choices, metadata, usage = [], {}, {}, None
    done = False

    def fail(message):
        raise StreamProtocolError(message, events)

    def part(value, label):
        if value is None:
            return ''
        if not isinstance(value, str):
            fail('Invalid SSE ' + label)
        return value

    def consume(payload):
        nonlocal done, usage
        if payload == '[DONE]':
            if done:
                fail('Duplicate SSE completion marker')
            done = True
            return
        if done:
            fail('SSE data arrived after completion marker')
        try:
            event = json.loads(payload)
        except ValueError:
            fail('Invalid JSON in SSE data record')
        if not isinstance(event, dict):
            fail('SSE record is not an object')
        events.append(event)
        if event.get('error') or event.get('code'):
            fail('Provider returned an error event')
        for key in ('id', 'created', 'model', 'system_fingerprint'):
            if key in event:
                if key != 'system_fingerprint' and key in metadata and metadata[key] != event[key]:
                    fail('SSE completion identity changed: ' + key)
                if event[key] is not None or key not in metadata:
                    metadata[key] = event[key]
        if event.get('usage') is not None:
            if not isinstance(event['usage'], dict):
                fail('Invalid SSE usage record')
            usage = event['usage']
        rows = event.get('choices', [])
        if not isinstance(rows, list):
            fail('SSE choices is not an array')
        for row in rows:
            if not isinstance(row, dict) or type(row.get('index')) is not int or row['index'] < 0:
                fail('Invalid completion choice index')
            state = choices.setdefault(row['index'], {'content': [], 'reasoning': [], 'tools': {}, 'finish': None})
            delta = row.get('delta') or {}
            if not isinstance(delta, dict):
                fail('Invalid completion delta')
            if state['finish'] is not None and any(delta.get(k) for k in ('content', 'reasoning_content', 'tool_calls')):
                fail('Completion continued after finish_reason')
            if delta.get('role') not in (None, 'assistant'):
                fail('Unexpected role in assistant SSE')
            state['content'].append(part(delta.get('content'), 'content'))
            state['reasoning'].append(part(delta.get('reasoning_content'), 'reasoning_content'))
            tool_parts = delta.get('tool_calls') or []
            if not isinstance(tool_parts, list):
                fail('Invalid tool_calls delta')
            for item in tool_parts:
                if not isinstance(item, dict) or type(item.get('index')) is not int or item['index'] < 0:
                    fail('Invalid tool-call index')
                if item.get('type') not in (None, 'function'):
                    fail('Unsupported tool-call type')
                tool = state['tools'].setdefault(item['index'], {'id': '', 'type': 'function', 'function': {'name': '', 'arguments': ''}})
                tool['id'] += part(item.get('id'), 'tool id')
                function = item.get('function') or {}
                if not isinstance(function, dict):
                    fail('Invalid function delta')
                for field in ('name', 'arguments'):
                    tool['function'][field] += part(function.get(field), 'function ' + field)
            finish = row.get('finish_reason')
            if finish is not None:
                if state['finish'] is not None and state['finish'] != finish:
                    fail('Conflicting finish reasons')
                state['finish'] = finish

    # SSE events are separated by a blank line; multiple data: lines are joined.
    pending = []
    for line in text.splitlines() + ['']:
        if not line.strip():
            if pending:
                consume('\n'.join(pending))
                pending = []
        elif line.startswith('data:'):
            pending.append(line[5:].lstrip(' '))
        elif line.startswith((':', 'event:', 'id:', 'retry:')):
            continue
        else:
            fail('Response is not a valid SSE stream')
    if not done:
        fail('SSE ended without [DONE]; refusing partial answer')
    if not choices:
        fail('SSE stream contained no completion choices')
    completed = []
    for index in sorted(choices):
        state = choices[index]
        if state['finish'] not in ('stop', 'tool_calls'):
            fail('SSE completion is unfinished or truncated: ' + str(state['finish']))
        msg = {'role': 'assistant', 'content': ''.join(state['content'])}
        if state['reasoning']:
            msg['reasoning_content'] = ''.join(state['reasoning'])
        tools = []
        for position, tool_index in enumerate(sorted(state['tools'])):
            tool = state['tools'][tool_index]
            if tool_index != position or not tool['id'] or not tool['function']['name']:
                fail('Incomplete tool-call identity')
            try:
                args = json.loads(tool['function']['arguments'])
            except ValueError:
                fail('Incomplete tool-call arguments')
            if not isinstance(args, dict):
                fail('Tool-call arguments must be an object')
            tools.append(tool)
        if tools:
            msg['tool_calls'] = tools
        elif state['finish'] == 'tool_calls':
            fail('Tool-call finish reason without a tool call')
        if not tools and not msg['content'].strip():
            fail('SSE returned no final answer or tool call')
        completed.append({'index': index, 'message': msg, 'finish_reason': state['finish']})
    result = dict(metadata, object='chat.completion', choices=completed,
                  moonshot_stream_events=events, moonshot_stream_done=True)
    if usage is not None:
        result['usage'] = usage
    return result


def _remaining(deadline, events=()):
    if deadline is None:
        return None
    left = deadline - time.monotonic()
    if left <= 0:
        raise StreamDeadlineError('Kimi request wall-clock deadline exceeded', events)
    return left


def _response_socket(response):
    """Locate urllib's HTTP socket without taking BufferedReader's read lock."""
    pending, seen = [(response, 0)], set()
    while pending:
        value, depth = pending.pop()
        if id(value) in seen:
            continue
        seen.add(id(value))
        if isinstance(value, socket.socket):
            return value
        if depth < 4:
            for name in ('fp', 'raw', '_sock', 'sock'):
                child = getattr(value, name, None)
                if child is not None:
                    pending.append((child, depth + 1))
    return None


@contextmanager
def _read_deadline(response, deadline):
    """Shutdown the active socket at deadline to interrupt blocked reads.

    No background request is created. The short-lived watchdog owns no HTTP
    work and is cancelled/joined before returning. response.close() is left to
    the opener context: closing a buffered file in the watchdog could block on
    its read lock, whereas socket.shutdown interrupts recv immediately.
    """
    left = _remaining(deadline)
    sock = _response_socket(response)
    timer = None
    expired = threading.Event()
    if sock is not None and left is not None:
        def interrupt():
            expired.set()
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        timer = threading.Timer(left, interrupt)
        timer.daemon = True
        timer.start()
    try:
        yield sock, expired
    finally:
        if timer is not None:
            timer.cancel()
            timer.join(timeout=.2)


def _read_body(response, *, streaming, deadline):
    """Read bounded chunks, stopping at [DONE] without waiting for HTTP EOF.

    HTTPResponse.read1 returns after one underlying read, so continually
    arriving bytes cannot reset a line-based timeout indefinitely. The socket
    watchdog covers an idle or blocked read. Simple injected test streams with
    only readline remain supported; production urllib responses have read1.
    """
    chunks, events, pending = [], [], []
    buffered = b''
    answers = {}
    total_bytes = 0

    def consume_event():
        nonlocal pending
        payload = b'\n'.join(pending).strip()
        pending = []
        if not payload:
            return False
        if payload == b'[DONE]':
            return True
        try:
            event = json.loads(payload)
        except (ValueError, UnicodeError) as exc:
            raise StreamProtocolError('Invalid JSON in SSE data record', events) from exc
        if not isinstance(event, dict):
            raise StreamProtocolError('SSE record is not an object', events)
        events.append(event)
        for choice in event.get('choices') or []:
            if not isinstance(choice, dict):
                continue  # Full schema validation follows in the decoder.
            delta = choice.get('delta') or {}
            content = delta.get('content') if isinstance(delta, dict) else None
            if isinstance(content, str) and content:
                index = choice.get('index', 0)
                text = answers.get(index, '') + content
                answers[index] = text[-12000:]
                reason = _loop_reason(text)
                if reason:
                    raise StreamRepetitionError('Kimi output loop: ' + reason, events)
        return False

    with _read_deadline(response, deadline) as (sock, expired):
        while True:
            left = _remaining(deadline, events)
            if sock is not None and left is not None and sock.fileno() >= 0:
                # Content-Length completion may close fp/socket after a nonempty read.
                # Let the next read observe EOF; do not set a timeout on a closed fd.
                # Socket idle timeout may already be shorter than the total
                # budget; preserve that stricter bound when set.
                current = sock.gettimeout()
                sock.settimeout(min(current, left) if current is not None else left)
            try:
                read1 = getattr(response, 'read1', None)
                chunk = read1(8192) if read1 is not None else response.readline()
            except Exception as exc:
                if expired.is_set() or (deadline is not None and time.monotonic() >= deadline):
                    raise StreamDeadlineError('Kimi request wall-clock deadline exceeded', events) from exc
                raise StreamProtocolError('Transport failed before complete response', events) from exc
            if expired.is_set():
                raise StreamDeadlineError('Kimi request wall-clock deadline exceeded', events)
            _remaining(deadline, events)
            if not chunk:
                if not streaming and isinstance(getattr(response, 'length', None), int) and response.length > 0:
                    raise StreamProtocolError('HTTP body ended before declared Content-Length', events)
                if streaming and buffered:
                    line = buffered.rstrip(b'\r')
                    if line.startswith(b'data:'):
                        pending.append(line[5:].lstrip(b' '))
                if streaming:
                    consume_event()
                return b''.join(chunks)  # Decoder rejects missing [DONE].
            chunks.append(chunk)
            total_bytes += len(chunk)
            if total_bytes > 32 * 1024 * 1024:
                raise StreamProtocolError('Response exceeded 32 MiB safety limit', events)
            if not streaming:
                continue
            buffered += chunk
            while b'\n' in buffered:
                line, buffered = buffered.split(b'\n', 1)
                line = line.rstrip(b'\r')
                if not line.strip():
                    if consume_event():
                        # Discard only unconsumed transport bytes after DONE;
                        # decode_openai_sse still validates all prior events.
                        return b''.join(chunks)[:-len(buffered)] if buffered else b''.join(chunks)
                elif line.startswith(b'data:'):
                    value = line[5:].lstrip(b' ')
                    if value.strip() == b'[DONE]':
                        consume_event()
                        return b''.join(chunks)[:-len(buffered)] if buffered else b''.join(chunks)
                    pending.append(value)


def _read_sse(response, deadline=None):
    """Compatibility entry point for callers supplying an absolute deadline."""
    return _read_body(response, streaming=True, deadline=deadline)


def stream_post(url, payload, key, timeout=300, retries=3, opener=None, extra_headers=None,
                total_timeout=None, deadline=None):
    """Drop-in HTTP transport; only /chat/completions receives stream=true.

    Each retry enters the supplied opener anew, preserving Moonshot queue rules.
    timeout bounds one request as well as its socket waits. total_timeout may
    explicitly set the complete retry budget; deadline is an optional absolute
    time.monotonic() deadline shared with the caller's queue/tool-loop budget.
    The earlier limit wins. A supplied opener must itself respect timeout and
    its queue deadline; arbitrary user callbacks/DNS resolution cannot safely
    be preempted by Python without leaving a background request thread.
    Invalid/partial/repeating output never retries automatically; its caller
    may choose one explicit finalization recovery using saved search context.
    Calling this function is a real API request unless an opener is injected.
    """
    streaming = urllib.parse.urlsplit(url).path.rstrip('/').endswith('/chat/completions')
    body = dict(payload, stream=True) if streaming else payload
    req = urllib.request.Request(url, data=json.dumps(body).encode('utf-8'), headers={
        'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json', **(extra_headers or {})})
    open_fn = opener or urllib.request.urlopen
    budget = float(timeout if total_timeout is None else total_timeout)
    if budget <= 0:
        raise ValueError('total_timeout must be positive')
    budget_end = time.monotonic() + budget
    deadline = min(float(deadline), budget_end) if deadline is not None else budget_end
    last = None
    for attempt in range(max(1, int(retries))):
        try:
            remaining = _remaining(deadline)
            with open_fn(req, timeout=min(float(timeout), remaining)) as response:
                _remaining(deadline)
                data = _read_body(response, streaming=streaming, deadline=deadline)
            return decode_openai_sse(data) if streaming else json.loads(data)
        except StreamProtocolError:
            raise
        except urllib.error.HTTPError as exc:
            # Error diagnostics never expose the authorization key.
            try:
                detail = _read_body(exc, streaming=False, deadline=deadline).decode('utf-8', 'replace')
            finally:
                exc.close()
            detail = (detail.replace(key, '[REDACTED]') if key else detail)[:300]
            last = RuntimeError(f'HTTP {exc.code}: {detail}')
            if exc.code in (400, 401, 403, 404):
                raise last
        except Exception as exc:
            last = exc
        if attempt < max(1, int(retries)) - 1:
            delay = 2 * (attempt + 1)
            if _remaining(deadline) <= delay:
                raise StreamDeadlineError('Kimi retry would exceed wall-clock deadline') from last
            time.sleep(delay)
    _remaining(deadline)
    raise last
