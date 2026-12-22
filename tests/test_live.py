"""Against a real server, when SANDBOX_KIT_URL names a workspace with a channel "room"."""
import json
import os
import subprocess
import sys
import time
import urllib.request

import pytest
from sandbox_kit.iot import Device

URL = os.environ.get("SANDBOX_KIT_URL")
KEY = os.environ.get("SANDBOX_KIT_KEY")  # an API key that reads, sends and controls
LIVE_APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "live_app.py")


def call(method, path, body=None, token=None):
    headers = {"Content-Type": "application/json", "User-Agent": "sandbox-kit-python-tests"}
    if token:
        headers["Authorization"] = "Bearer " + token
    r = urllib.request.Request(URL + path, json.dumps(body).encode() if body is not None else None, headers, method=method)
    with urllib.request.urlopen(r, timeout=30) as f:
        return json.loads(f.read())


@pytest.mark.skipif(not URL, reason="SANDBOX_KIT_URL is not set")
def test_live(tmp_path):
    hardware = "py-%d" % time.time()
    device = Device(URL, hardware_id=hardware, hardware="python", store=str(tmp_path / "token"))
    errors, beeps, longest = [], [], [0]
    device.on_error(lambda e: errors.append(str(e)))
    device.on_desired(lambda s: device.report({"led": s["led"]}) if "led" in s else None)

    @device.on_command("beep")
    def beep(args):
        beeps.append(args)
        return {"beeped": args["ms"]}

    def until(what, check, seconds=80):
        end, look = time.monotonic() + seconds, 0
        while time.monotonic() < end:
            waiting, t = device.phase == "waiting", time.monotonic()
            device.loop()
            if waiting and device.phase == "waiting":
                longest[0] = max(longest[0], time.monotonic() - t)
            if time.monotonic() > look:
                if check():
                    return
                look = time.monotonic() + 0.3
            time.sleep(0.002)
        raise AssertionError("not in time: %s; %s" % (what, errors))

    device.start()
    until("hello", lambda: device.name)
    remote = call("POST", "/hello", {"hardware_id": hardware + "-remote"})["temporary_token"]
    device.send("room", {"temperature": 21.5})
    until("the record", lambda: [r["values"] for r in call("GET", "/channels/room/records?device=" + device.name)["records"]] == [{"temperature": 21.5}])
    call("POST", "/devices/%s/state/set" % device.name, {"led": "on"}, remote)
    until("the LED", lambda: call("GET", "/devices/%s/state" % device.name, token=remote)["reported"].get("led") == "on")
    until("waiting", lambda: device.phase == "waiting")
    c = call("POST", "/devices/%s/commands" % device.name, {"name": "beep", "args": {"ms": 100}}, remote)["commands"][0]["id"]
    until("the result", lambda: call("GET", "/devices/%s/commands/%s" % (device.name, c), token=remote)["command"]["status"] == "done", 15)
    device.stop()
    assert beeps == [{"ms": 100}]
    assert longest[0] < 0.1, "loop() goes on while it waits"
    assert errors == []


@pytest.mark.skipif(not (URL and KEY), reason="SANDBOX_KIT_URL and SANDBOX_KIT_KEY are not set")
def test_app():
    r = subprocess.run([sys.executable, LIVE_APP, URL, "py-app-%d" % time.time()], capture_output=True, text=True, timeout=200)
    assert r.returncode == 0 and r.stdout.endswith("PASSED\n"), r.stdout + r.stderr
