"""Plays the scenarios shared by every client library (scenarios/iot.json) in virtual time. Runs on
Python and on MicroPython:  python tests/scenario_runner.py  /  micropython tests/scenario_runner.py"""

import json
import sys

here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
sys.path.insert(0, here + "/../src")

from sandbox_kit.http import BUSY, DONE, FAILED
from sandbox_kit.iot import Device


class Fake:
    def __init__(self):
        self.requests = []
        self.state = FAILED
        self.error = "lost"
        self.status = 0
        self.answer = b""
        self.retry_after = None

    def post(self, path, body, token=None, key=None):
        assert self.state != BUSY, "two requests at once"
        self.requests.append((path, json.loads(body), token, key))
        self.state = BUSY
        return True

    def poll(self):
        return self.state

    def cut(self):
        self.state = FAILED


class Store:
    token = None

    def load(self, workspace):
        return self.token

    def save(self, workspace, token):
        self.token = token


def contains(whole, part):
    if isinstance(part, list):
        return isinstance(whole, list) and len(whole) == len(part) and all(contains(w, p) for w, p in zip(whole, part))
    if isinstance(part, dict):
        return isinstance(whole, dict) and all(k in whole and contains(whole[k], v) for k, v in part.items())
    return whole == part


def play(file, scenario):
    time = [1000000]
    net, store, told = Fake(), Store(), []
    o = scenario.get("device", {})
    d = Device("https://example.test/v1/w/0000000000000000", hardware_id="aa:01", hardware="test", firmware_version="1.0.0",
               provisioning_token=o.get("provisioning_token"), max_records=o.get("max_records"), store=store, http=net,
               clock=lambda: time[0], random32=lambda: 0)
    d.on_hello(lambda name: told.append({"event": "hello", "name": name}))
    d.on_command(None, lambda c: told.append({"event": "command", "id": c["id"], "name": c["name"]}))
    d.on_desired(lambda v: told.append({"event": "desired", "value": v, "version": d._have["desired"]}))
    d.on_config(lambda v: told.append({"event": "config", "value": v, "version": d._have["config"]}))
    d.on_device_token(lambda t: told.append({"event": "device_token", "token": t}))
    d.on_dropped(lambda n, why: told.append({"event": "dropped", "count": n, "reason": why}))
    d.on_error(lambda e: told.append({"event": "error", "code": e.code}))
    seen, keys = 0, {}

    def settle():
        for _ in range(4):
            d.loop()

    def wait(ms):
        settle()
        while ms > 0:
            step = 997 if ms > 2000 else 1
            time[0] += step
            ms -= step
            d.loop()
        settle()

    for i, s in enumerate(scenario["steps"]):
        at = "step %d %s" % (i + 1, json.dumps(s))
        if "call" in s:
            if s["call"] == "start":
                d.start()
            elif s["call"] == "send":
                d.send(s["channel"], s["record"])
            elif s["call"] == "report":
                d.report(s["state"])
            elif s["call"] == "result":
                d.result(s["id"], s["status"] == "done", s["result"])
            settle()
        elif "request" in s:
            settle()
            assert len(net.requests) == seen + 1, "%s: %d requests on the way" % (at, len(net.requests) - seen)
            path, body, token, key = net.requests[seen]
            seen += 1
            assert path == s["request"], at
            assert contains(body, s.get("body", {})), "%s: sent %s" % (at, body)
            assert not any(k in body for k in s.get("without", [])), "%s: sent %s" % (at, body)
            if "auth" in s:
                assert token == s["auth"], "%s: token %s" % (at, token)
            if "key" in s:
                if s["key"] is None:
                    assert key is None, at
                elif s["key"] in keys:
                    assert key == keys[s["key"]][0], at + ": another key"
                else:
                    assert key and key not in [k[0] for k in keys.values()], at + ": the key"
                    keys[s["key"]] = (key, body)
            if "body_same_as" in s:
                first = dict(keys[s["body_same_as"]][1])
                first.pop("have", None)
                body.pop("have", None)
                assert first == body, at + ": another body"
        elif "answer" in s:
            assert net.state == BUSY, at + ": nothing to answer"
            answer = dict(file["hello_ok" if net.requests[-1][0] == "/hello" else "sync_ok"]) if s["answer"] == 200 else {}
            answer.update(s.get("body", {}))
            net.status, net.answer = s["answer"], json.dumps(answer).encode()
            net.retry_after = int(s["headers"]["Retry-After"]) if "headers" in s else None
            net.state = DONE
            settle()
        elif "lost" in s:
            net.state = FAILED
            settle()
        elif "cut" in s:
            settle()
            assert len(net.requests) == seen + 1, at + ": not given up"
        elif "quiet" in s:
            wait(s["quiet"])
            assert len(net.requests) == seen, "%s: sent %s" % (at, net.requests[seen:])
        elif "pass" in s:
            wait(s["pass"])
        elif "event" in s:
            found = [e for e in told if e["event"] == s["event"]]
            assert found and contains(found[0], s), "%s: told %s" % (at, told)
            told.remove(found[0])
        elif "no_event" in s:
            assert not any(e["event"] == s["no_event"] for e in told), "%s: told %s" % (at, told)
        elif "store" in s:
            assert store.token == s["store"], at
        else:
            raise AssertionError("unknown " + at)


def main():
    with open(here + "/scenarios/iot.json") as f:
        file = json.load(f)
    bad = 0
    for s in file["scenarios"]:
        try:
            play(file, s)
            print("ok   ", s["name"])
        except AssertionError as e:
            bad += 1
            print("FAIL ", s["name"], "\n     ", e)
    print("%d passed, %d failed" % (len(file["scenarios"]) - bad, bad))
    return bad


if __name__ == "__main__":
    if main():
        sys.exit(1)
