"""App against a small server in memory, in virtual time."""
import json
from datetime import datetime, timezone
from urllib.parse import parse_qsl, unquote

import pytest
from sandbox_kit.http import BUSY, DONE, FAILED
from sandbox_kit.iot_app import App, Error

TYPES = {"channels": "channel", "devices": "device", "vars": "var", "commands": "command"}


class Server:
    """What /watch and the reads answer, as the real server does."""

    def __init__(self):
        self.time = 0
        self.versions = {"channels:room": 1, "devices:lamp": 1, "vars:mode": 1, "commands:7": "queued"}
        self.requests = []
        self.fail = None
        self.next = 0
        self.at = []  # (time, what to do then)
        self.connections = []

    def http(self):
        c = Connection(self)
        self.connections.append(c)
        return c

    def sleep(self, ms):
        end = self.time + ms
        while self.at and min(self.at)[0] <= end:
            due = min(self.at)
            self.at.remove(due)
            self.time = max(self.time, due[0])
            due[2]()
        self.time = end

    def later(self, ms, do):
        self.at.append((self.time + ms, len(self.at), do))

    def bump(self, id, v=None):
        self.versions[id] = v or self.versions[id] + 1

    @property
    def waiting(self):
        return [c for c in self.connections if c.wait]

    def answer(self, r):
        """(status, JSON), or None: it waits."""
        path, q, v = r["path"], r["q"], self.versions
        if path == "/watch":
            ids = ["%s:%s" % (k, n) for k in TYPES if k in q for n in q[k].split(",")]
            if [i for i in ids if i not in v]:
                return 404, {"error": "not_found", "message": "no such thing"}
            now = json.dumps({i: v[i] for i in ids})
            if "cursor" not in q:
                return 200, {"changes": [], "cursor": now, "next_watch": 0}
            before = json.loads(q["cursor"])
            changed = [i.split(":") for i in ids if before[i] != v[i]]
            if not changed:
                return None
            return 200, {"cursor": now, "next_watch": self.next, "changes": [{"type": TYPES[k], "id" if k == "commands" else "name": n} for k, n in changed]}
        kind, name, *rest = [unquote(x) for x in path[1:].split("/")]
        rest = "/".join(rest)
        n = v.get("%s:%s" % (kind, name))
        if n is None:
            return 404, {"error": "not_found", "message": "no such %s" % kind}
        command = {"id": "7", "device": name, "name": "beep", "status": v["commands:7"], "args": {}, "result": {"beeped": True}}
        return 200, {"latest": {"record": {"values": {"n": n}}}, "state": {"device": name, "reported": {"v": n}}, "commands": {"commands": [command]},
                     "commands/7": {"command": command}, "": {"value": n},
                     "records": {"records": [{"values": {"n": 1 if "cursor" in q else 2}}], "next_cursor": None if "cursor" in q else "p 2"}}.get(rest, {})


class Connection:
    def __init__(self, server):
        self.server = server
        self.wait = None

    def request(self, method, path, body=None, token=None, key=None):
        path, _, q = path.partition("?")
        r = {"method": method, "path": path, "q": dict(parse_qsl(q)), "body": body and json.loads(body), "token": token, "key": key}
        self.server.requests.append(r)
        self.status, self.answer, self.retry_after, self.error = 0, b"", None, ""
        f = self.server.fail and self.server.fail(path)
        if f == "refused":
            self.error = "could not connect"
            return False
        self.state, self.wait = FAILED if f == "lost" else BUSY, None if f == "lost" else r
        return True

    def poll(self):
        if self.wait:
            a = self.server.answer(self.wait)
            if a:
                self.status, self.answer, self.state, self.wait = a[0], json.dumps(a[1]).encode(), DONE, None
        return self.state

    def cut(self):
        self.wait, self.state = None, FAILED


def setup(**options):
    s = Server()
    app = App("https://example.test/v1/w/0000000000000000", http=s.http, clock=lambda: s.time, sleep_ms=s.sleep, random32=lambda: 0, **options)
    errors = []
    app.on_error(errors.append)
    return s, app, errors


def run(s, app, ms=20):
    end = s.time + ms
    while s.time < end:
        app.loop()
        s.sleep(1)
    app.loop()


def watches(s):
    return [r for r in s.requests if r["path"] == "/watch"]


def test_everything_followed_is_in_one_wait():
    s, app, errors = setup(key="ak_1")
    got = []

    @app.on_record("room")
    def room(r):
        got.append("room %d" % r["values"]["n"])

    app.on_state("lamp", lambda x: got.append("lamp %d" % x["reported"]["v"]))
    app.on_variable("mode", lambda v: got.append("mode %d" % v))
    run(s, app)
    assert sorted(got) == ["lamp 1", "mode 1", "room 1"]
    assert len(watches(s)) == 2, "the cursor of now, then one wait"
    q = watches(s)[1]["q"]
    assert (q["channels"], q["devices"], q["vars"], q["wait"]) == ("room", "lamp", "mode", "25")
    assert s.requests[0]["token"] == "ak_1"
    before = len(s.requests)
    s.bump("devices:lamp")
    run(s, app)
    assert got[3:] == ["lamp 2"]
    assert len(s.requests) == before + 2, "reads only what changed, and waits again"
    app.close()
    assert not s.waiting
    assert errors == []


def test_following_more_and_forgetting_while_it_waits():
    s, app, _ = setup()
    got = []
    app.on_record("room", lambda r: got.append("a%d" % r["values"]["n"]))
    run(s, app)
    b = app.on_record("room", lambda r: got.append("b%d" % r["values"]["n"]))
    run(s, app)
    assert got == ["a1", "b1"], "the second one is told what is known"
    assert len(watches(s)) == 2, "the same thing: no new request"
    lamp = app.on_state("lamp", lambda _: got.append("lamp"))
    s.bump("channels:room")
    run(s, app)
    assert sorted(got[2:]) == ["a2", "b2", "lamp"], "nothing missed, nothing told twice"
    app.forget(b)
    app.forget(lamp)
    run(s, app)
    assert len(s.waiting) == 1
    assert "devices" not in watches(s)[-1]["q"]
    s.bump("channels:room")
    run(s, app)
    assert got[-1] == "a3" and len(got) == 6


@pytest.mark.parametrize("how", ["lost", "refused"])
def test_a_lost_connection(how):
    s, app, errors = setup()
    got = []
    app.on_record("room", lambda r: got.append(r["values"]["n"]))
    run(s, app)
    s.fail = lambda path: how
    s.waiting[0].cut()
    run(s, app)
    assert errors == [], "one failure is not told"
    s.bump("channels:room")
    run(s, app, 1000)
    assert len(errors) == 1, "the second is"
    s.fail = None
    n = len(s.requests)
    run(s, app, 1900)
    assert len(s.requests) == n, "slower the second time"
    run(s, app, 200)
    assert got == [1, 2]


def test_a_wrong_name_is_dropped_and_the_rest_goes_on():
    s, app, errors = setup()
    got, wrong = [], []
    app.on_record("room", lambda r: got.append(r["values"]["n"]))
    app.on_record("rooom", got.append, error=wrong.append)
    app.on_variable("nothing", got.append)
    run(s, app)
    assert got == [1]
    assert (wrong[0].status, str(wrong[0])) == (404, "404 not_found: channel rooom: no such channels")
    assert [e.message for e in errors] == ["variable nothing: no such vars"]
    s.bump("channels:room")
    run(s, app)
    assert got == [1, 2]


def test_a_refusal_of_nothing_in_particular():
    s, app, errors = setup()
    app.on_record("room", lambda r: None)
    s.answer, answer = lambda r: (400, {"error": "bad", "message": "no"}) if r["path"] == "/watch" else answer(r), s.answer
    run(s, app, 3500)
    assert [e.code for e in errors] == ["bad", "bad", "bad"]
    assert len(watches(s)) == 3, "slower and slower"


def test_the_pace_of_the_server():
    s, app, _ = setup()
    app.on_record("room", lambda r: None)
    run(s, app)
    s.next = 30
    s.bump("channels:room")
    run(s, app)
    n = len(watches(s))
    run(s, app, 29900)
    assert len(watches(s)) == n
    run(s, app, 200)
    assert len(watches(s)) == n + 1


def test_a_command_and_its_result():
    s, app, _ = setup()
    got = []
    app.on_record("room", lambda r: got.append(r["values"]["n"]))
    c = app.command("lamp", "beep", {"ms": 100}, expires_s=60)
    r = s.requests[0]
    assert (r["method"], r["path"], r["body"]) == ("POST", "/devices/lamp/commands", {"name": "beep", "args": {"ms": 100}, "expires_s": 60})
    assert len(r["key"]) == 32
    s.later(500, lambda: s.bump("commands:7", "delivered"))
    s.later(700, lambda: s.bump("channels:room"))
    s.later(900, lambda: s.bump("commands:7", "done"))
    assert c.finished() is c
    assert (c.status, c.result) == ("done", {"beeped": True})
    assert got == [1, 2], "the rest is told meanwhile"
    run(s, app)
    assert "commands" not in watches(s)[-1]["q"]
    s.versions["commands:7"] = "queued"
    with pytest.raises(Error, match="it is queued"):
        app.command("lamp", "beep").finished(timeout_ms=2000)
    s.later(100, app.close)
    with pytest.raises(Error, match="closed"):
        app.command("lamp", "beep").finished()


def test_waiting_for_a_command_inside_a_function_that_is_told():
    s, app, _ = setup()
    got = []

    @app.on_record("room")
    def room(r):
        if r["values"]["n"] == 2:
            s.later(300, lambda: s.bump("commands:7", "done"))
            got.append(app.command("lamp", "beep").finished().status)

    run(s, app)
    s.bump("channels:room")
    run(s, app)
    assert got == ["done"]


def test_sending_again():
    s, app, _ = setup()
    left = ["lost", "refused"]
    s.fail = lambda path: left.pop() if left else None
    app.send("room", {"n": 1})
    assert len(s.requests) == 3
    assert len({r["key"] for r in s.requests}) == 1
    assert s.time >= 3000
    s.requests.clear()
    with pytest.raises(Error) as e:
        app.latest("nothing")
    assert (e.value.status, e.value.code, len(s.requests)) == (404, "not_found", 1), "a refusal is not repeated"


def test_names_dates_and_pages():
    s, app, _ = setup()
    s.versions["channels:a/部屋"] = 1
    day = datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert [r["values"]["n"] for r in app.all_records("a/部屋", start=day)] == [2, 1]
    q = {"from": "2026-01-01T00:00:00+00:00", "limit": "100"}
    assert [r["q"] for r in s.requests] == [q, dict(q, cursor="p 2")]
    with pytest.raises(ValueError):
        app.latest("")
    with pytest.raises(ValueError):
        app.command_all("beep")
    with pytest.raises(ValueError):
        App("https://iot.sandbox-kit.com/w/abc")


def test_with_one_connection():
    s, app, errors = setup(one_connection=True)
    assert len(s.connections) == 1
    got = []
    app.on_record("room", lambda r: got.append(r["values"]["n"]))
    app.on_variable("mode", lambda v: got.append("mode"))
    for _ in range(3):
        app.loop()  # in the middle of reading
        assert app.latest("room")["values"]["n"] == 1
    run(s, app)
    assert sorted(got, key=str) == [1, "mode"]
    assert s.waiting
    s.bump("channels:room")  # just before the wait is ended
    app.set_desired("lamp", {"led": "on"})
    run(s, app)
    assert got[2:] == [2] and s.waiting
    s.later(300, lambda: s.bump("commands:7", "done"))
    assert app.command("lamp", "beep").finished().status == "done"
    assert errors == []


def test_waiting_for_a_state():
    s, app, _ = setup()
    s.later(500, lambda: s.bump("devices:lamp"))
    s.later(900, lambda: s.bump("devices:lamp"))
    assert app.wait_state("lamp", {"v": 3}) == {"v": 3}
    assert 900 <= s.time < 1000
    assert app.wait_state("lamp", lambda reported: reported["v"] > 2) == {"v": 3}, "it is so already"
    with pytest.raises(Error, match=r"lamp: not \{'v': 9\} in 2 s; it is \{'v': 3\}"):
        app.wait_state("lamp", {"v": 9}, timeout_ms=2000)
    with pytest.raises(Error, match="no such devices"):
        app.wait_state("lam", {"v": 9})
    run(s, app)
    assert not s.waiting, "nothing is followed any more"


def test_waiting_for_a_record():
    s, app, _ = setup()
    all = [{"received": "2026-01-01T00:00:01.000Z", "values": {"n": 1}}]

    def arrive(n):
        all.insert(0, {"received": "2026-01-01T00:00:0%d.000Z" % n, "values": {"n": n}})
        s.bump("channels:room")

    s.answer, answer = lambda r: (200, {"records": all, "next_cursor": None}) if r["path"].endswith("/records") else answer(r), s.answer
    assert app.wait_record("room", {"n": 1}) is not None, "one that is there already"
    s.later(300, lambda: (arrive(2), arrive(3)))  # at once: both are looked at
    assert app.wait_record("room", {"n": 2})["values"] == {"n": 2}
    s.later(300, lambda: arrive(4))
    assert app.wait_record("room", lambda v: v["n"] > 0, after=all[0])["values"] == {"n": 4}
    with pytest.raises(Error, match="room: not"):
        app.wait_record("room", {"n": 4}, after=all[0], timeout_ms=1000)
