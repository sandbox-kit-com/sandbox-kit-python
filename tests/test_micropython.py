"""The same on MicroPython, when MICROPYTHON is the path of its Unix port."""
import json
import os
import subprocess
import threading
import time

import pytest
from files_server import Server as FilesServer
from odd_server import Server
from test_live import KEY, URL, call

MICROPYTHON = os.environ.get("MICROPYTHON")
HERE = os.path.dirname(os.path.abspath(__file__))
pytestmark = pytest.mark.skipif(not MICROPYTHON, reason="MICROPYTHON is not set")


def micro(script, *args, timeout=60):
    r = subprocess.run([MICROPYTHON, os.path.join(HERE, script), *args], capture_output=True, text=True, timeout=timeout)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.splitlines()


def test_scenarios():
    assert micro("scenario_runner.py")[-1].endswith(" 0 failed")


def test_http():
    server = Server()
    assert micro("micro_http.py", "http://127.0.0.1:%d/base" % server.port, "plain", "chunked", "continue", "until-close", "plain", "drop",
                 "truncated", "slow", "short", "sleep", "plain", "busy", "too-long", "plain") == [
        "plain done 200 11 None free", "chunked done 200 718 None free", "continue done 200 11 None free", "until-close done 200 11 None free",
        "plain done 200 11 None free", "drop done 200 11 None free", "truncated failed 200 0 None free", "slow done 200 11 None free",
        "short done 200 11 None free", "plain done 200 11 None free", "busy done 429 11 30 free", "too-long failed 200 0 None free",
        "plain done 200 11 None free"]
    assert [r[1] for r in server.requests].count("/base/drop") == 1


@pytest.mark.skipif(not URL, reason="SANDBOX_KIT_URL is not set")
def test_live(tmp_path):
    hardware = "mpy-%d" % time.time()
    out = []
    t = threading.Thread(target=lambda: out.extend(micro("micro_live.py", URL, hardware, str(tmp_path / "token"), "95", timeout=130)))
    t.start()
    time.sleep(5)
    remote = call("POST", "/hello", {"hardware_id": hardware + "-remote"})["temporary_token"]
    name = "mpy-" + hardware[-4:]
    call("POST", "/devices/%s/state/set" % name, {"led": "on"}, remote)
    end = time.time() + 80
    while time.time() < end and call("GET", "/devices/%s/state" % name, token=remote)["reported"].get("led") != "on":
        time.sleep(1)
    started = time.time()
    c = call("POST", "/devices/%s/commands" % name, {"name": "beep", "args": {"ms": 100}}, remote)["commands"][0]["id"]
    while time.time() < started + 10 and call("GET", "/devices/%s/commands/%s" % (name, c), token=remote)["command"]["status"] != "done":
        time.sleep(0.1)
    assert time.time() - started < 8
    t.join()
    assert out[0] == "HELLO %s none" % name and "BEEP 100" in out, out
    assert not [x for x in out if x.startswith("ERROR")], out
    assert int(out[-1].split()[1]) < 100
    assert [r["values"] for r in call("GET", "/channels/room/records?device=" + name)["records"]] == [{"temperature": 21.5}]


@pytest.mark.skipif(not (URL and KEY), reason="SANDBOX_KIT_URL and SANDBOX_KIT_KEY are not set")
def test_app():
    assert micro("live_app.py", URL, "mpy-app-%d" % time.time(), timeout=200)[-1] == "PASSED"


def test_files(monkeypatch):
    monkeypatch.setenv("SANDBOX_KIT_KEY", "ak_1")
    server = FilesServer()
    server.wait = True
    assert micro("files_main.py", server.url, "cam1")[-1] == "PASSED"


@pytest.mark.skipif(not (URL and KEY), reason="SANDBOX_KIT_URL and SANDBOX_KIT_KEY are not set")
def test_files_live():
    assert micro("files_main.py", URL, "mpy-files-%d" % os.getpid(), "live", timeout=200)[-1] == "PASSED"
