"""iot_gateway: a device that carries others. On Python, and on MicroPython when MICROPYTHON is set."""
import json
import os
import subprocess
import time
import urllib.request

import pytest
from sandbox_kit.iot import Device
from sandbox_kit.iot_gateway import Gateway
from test_key import HERE, URL, runtimes


class Fake:
    """Answers each request at the next poll()."""

    error, retry_after, status = "", None, 200

    def __init__(self):
        self.sent, self.answers = [], []

    def post(self, path, body, token=None, key=None):
        self.sent.append((path, json.loads(body), key))
        return True

    def poll(self):
        if self.sent[-1][0] == "/hello":
            j = {"device": "gw", "authentication": "token", "temporary_token": "t", "epoch_ms": 1800000000000, "next_sync": 60}
        else:
            j = {"next_sync": 60, "epoch_ms": 1800000000000}
            j.update(self.answers.pop(0) if self.answers else {})
        self.answer = json.dumps(j)
        return 2

    def cut(self):
        pass


def test_children():
    now, http = [0], Fake()
    device = Device("http://x/v1/w/w1", hardware_id="gw-1", http=http, clock=lambda: now[0], random32=lambda: 0)
    gateway = Gateway(device)

    def run(ms):
        for _ in range(ms // 100):
            now[0] += 100
            device.loop()
        return [body for path, body, _ in http.sent if path == "/sync"]

    device.start()
    run(1000)
    child, errors, states, beeps = gateway.child("a1", hardware="thermo"), [], [], []
    child.on_error(lambda e: errors.append(e.code))
    child.on_desired(states.append)
    child.on_command("beep", lambda args: beeps.append(args))
    child.send("cold", {"t": 4})
    http.answers = [{"children": {"a1": {"device": "thermo-a1", "desired": {"value": {"led": "on"}, "version": 3},
                                        "commands": [{"id": "7", "name": "beep", "args": {}}], "last_command": 7}}}]
    sent = run(2000)
    assert sent[0]["children"]["a1"]["records"] == {"cold": [{"t": 4, "time": 1800000000000 + 850}]}
    assert sent[0]["children"]["a1"]["hardware"] == "thermo" and "have" not in sent[0]["children"]["a1"]
    assert (child.name, states, beeps) == ("thermo-a1", [{"led": "on"}], [{}])
    # The result goes up by itself, and the same command is not run again.
    http.answers = [{"children": {"a1": {"device": "thermo-a1", "commands": [{"id": "7", "name": "beep", "args": {}}], "last_command": 7}}}]
    sent = run(3000)
    assert sent[1]["children"]["a1"]["results"][0]["id"] == "7" and sent[1]["children"]["a1"]["have"] == {"desired": 3, "commands": 7}
    assert len(beeps) == 1
    # Not heard for a minute: it is not named any more, so that it goes offline.
    now[0] += 61000
    count = len(sent)
    device.send("room", {"n": 1})
    assert "children" not in run(2000)[count]
    child.heard()
    now[0] += 61000  # the next sync came late: still named once
    device.send("room", {"n": 2})
    assert run(2000)[count + 1]["children"] == {"a1": {"hardware": "thermo", "have": {"desired": 3, "commands": 7}}}
    http.answers = [{"children": {"a1": {"error": "conflict", "message": "it says hello itself"}}}]
    child.log("hi")
    run(2000)
    assert errors == ["conflict"]


@pytest.mark.skipif(not (URL and os.environ.get("SANDBOX_KIT_CONSOLE")), reason="SANDBOX_KIT_URL and SANDBOX_KIT_CONSOLE are not set")
@runtimes
def test_live(runtime):
    def screen(method, path, body=None):
        r = urllib.request.Request(URL.replace("/v1/w/", "/_console/w/") + path, json.dumps(body).encode() if body is not None else None,
                                   {"Content-Type": "application/json", "X-CSRF-Token": "test", "User-Agent": "sandbox-kit-python-tests"}, method=method)
        with urllib.request.urlopen(r, timeout=30) as f:
            return json.loads(f.read())

    hardware = "gw%d" % time.time_ns()
    with urllib.request.urlopen(urllib.request.Request(URL + "/hello", json.dumps({"hardware_id": hardware, "hardware": "test"}).encode(), {"Content-Type": "application/json"})) as f:
        name = json.loads(f.read())["device"]
    profile = "gateway-%d" % time.time_ns()
    screen("POST", "/profiles", {"name": profile})
    screen("POST", "/profiles/%s/provisioning" % profile, {"communication": "gateway"})
    screen("POST", "/devices/" + name, {"profile": profile})
    p = subprocess.Popen([runtime, os.path.join(HERE, "gateway_live.py"), URL, hardware, "15"], stdout=subprocess.PIPE, text=True,
                         env=dict(os.environ, PYTHONUNBUFFERED="1"))
    lines = []
    while not lines or not lines[-1].startswith("CHILDREN"):
        lines.append(p.stdout.readline())
        assert lines[-1] and not lines[-1].startswith("ERROR"), lines
    _, one, two = lines[-1].split()
    screen("POST", "/devices/%s/commands" % one, {"name": "beep", "args": {"ms": 100}})
    screen("POST", "/devices/%s/state" % two, {"desired": {"led": "on"}})
    rest = p.communicate(timeout=40)[0]
    assert "BEEP 100" in rest and "DESIRED {'led': 'on'}" in rest and "ERROR" not in rest, rest
    assert screen("GET", "/devices/%s/commands" % one)["commands"][0]["result"] == {"beeped": 100}
    assert screen("GET", "/devices/" + two)["device"]["gateway"] == name
    records = json.loads(urllib.request.urlopen(URL + "/channels/room/records?device=" + one).read())["records"]
    assert sorted(r["values"]["n"] for r in records) == [0, 1, 2]
