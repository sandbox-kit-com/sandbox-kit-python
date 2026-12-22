"""Http: every way a server may answer, and never holding up the program."""
import time

import pytest
from odd_server import Server
from sandbox_kit.http import BUSY, DONE, FAILED, Http, split_url


def ask(http, path, body="{}"):
    longest, state = 0, BUSY if http.post(path, body, "tt_1", "k-1") else FAILED
    end = time.monotonic() + 5
    while state == BUSY and time.monotonic() < end:
        t = time.monotonic()
        state = http.poll()
        longest = max(longest, time.monotonic() - t)
        time.sleep(0.001)
    assert longest < 0.1, "poll() returns at once"
    return state, http.status, len(http.answer), http.retry_after


def test_answers():
    server = Server()
    http = Http("http://127.0.0.1:%d/base/" % server.port, max_answer=4000)
    ok = (DONE, 200, 11, None)
    assert ask(http, "/plain") == ok
    assert ask(http, "/chunked", "x" * 3000) == (DONE, 200, 718, None)
    assert http.answer.endswith(b'yy"}')
    assert ask(http, "/continue") == ok
    assert ask(http, "/until-close") == ok
    assert ask(http, "/plain") == ok
    assert ask(http, "/drop") == ok, "a kept connection was closed: once more on a new one"
    assert ask(http, "/truncated")[0] == FAILED
    assert ask(http, "/slow") == ok
    assert ask(http, "/short") == ok
    time.sleep(1.5)
    assert ask(http, "/plain") == ok
    assert ask(http, "/busy") == (DONE, 429, 11, 30)
    assert ask(http, "/too-long")[0] == FAILED
    assert ask(http, "/plain") == ok
    assert [r[0] for r in server.requests[:4]] == [1, 1, 1, 1], "one connection is used again"
    paths = [r[1] for r in server.requests]
    short = paths.index("/base/short")
    assert server.requests[short + 1][0] != server.requests[short][0], "one the server is about to close is not"
    assert paths.count("/base/drop") == 1
    _, path, headers, _ = server.requests[0]
    assert (path, headers["authorization"], headers["idempotency-key"], headers["host"]) == ("/base/plain", "Bearer tt_1", "k-1", "127.0.0.1:%d" % server.port)
    assert len(server.requests[1][3]) == 3000


def test_no_server():
    http = Http("http://127.0.0.1:1", timeout=1)
    assert not http.post("/", "{}")
    assert "could not connect" in http.error


def test_urls():
    assert split_url("https://a.test/v1/w/x/") == (True, "a.test", 443, "/v1/w/x")
    assert split_url("http://a.test:8080") == (False, "a.test", 8080, "")
    with pytest.raises(ValueError):
        split_url("a.test")
