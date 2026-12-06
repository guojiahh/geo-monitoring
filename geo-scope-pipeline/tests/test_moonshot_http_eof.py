"""Real HTTPResponse EOF regressions using local IPC, never provider APIs."""
import json
import socket
import sys
from contextlib import contextmanager
from http.client import HTTPResponse
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from geo.moonshot_stream import StreamProtocolError, stream_post


def http_opener(body, extra_declared_bytes=0):
    @contextmanager
    def open_response(request, timeout=None):
        client, server = socket.socketpair()
        response = None
        try:
            server.sendall(
                b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: "
                + str(len(body) + extra_declared_bytes).encode()
                + b"\r\n\r\n" + body
            )
            server.shutdown(socket.SHUT_WR)
            response = HTTPResponse(client)
            # urllib gives ownership to the response's file, then closes its
            # original socket reference. The last read may close the descriptor.
            client.close()
            response.begin()
            yield response
        finally:
            if response is not None:
                response.close()
            client.close()
            server.close()
    return open_response


def test_complete_content_length_json_survives_socket_autoclose():
    expected = {"search_results": [{"title": "test", "url": "https://example.invalid"}]}
    body = json.dumps(expected).encode()
    actual = stream_post("https://offline.invalid/v1/tools/search", {}, "offline-key",
                         opener=http_opener(body), timeout=2, retries=1)
    assert actual == expected


def test_parseable_json_prefix_cannot_hide_http_truncation():
    body = b'{"search_results": []}'
    with pytest.raises(StreamProtocolError, match="Content-Length"):
        stream_post("https://offline.invalid/v1/tools/search", {}, "offline-key",
                    opener=http_opener(body, extra_declared_bytes=10), timeout=2, retries=1)


@pytest.mark.parametrize("done", [True, False])
def test_http_sse_still_requires_done_marker(done):
    event = {"id": "offline", "model": "offline", "created": 1,
             "choices": [{"index": 0, "delta": {"role": "assistant", "content": "answer"},
                          "finish_reason": "stop"}]}
    body = ("data: " + json.dumps(event) + "\n\n" + ("data: [DONE]\n\n" if done else "")).encode()
    def call():
        return stream_post("https://offline.invalid/v1/chat/completions", {}, "offline-key",
                           opener=http_opener(body), timeout=2, retries=1)
    if done:
        assert call()["choices"][0]["message"]["content"] == "answer"
    else:
        with pytest.raises(StreamProtocolError, match=r"without \[DONE\]"):
            call()
