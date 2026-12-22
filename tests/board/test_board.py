"""MicroPython on a real ESP32 against a real server. Needs .env (see .env.example):

    uv run --group board --env-file .env pytest tests/board -s

It erases the board, writes MICROPYTHON_FIRMWARE, and erases it again at the end (Wi-Fi is on it).
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from queue import Empty, Queue

import pytest

PORT = os.environ.get("TEST_SERIAL_PORT_ESP32")
FIRMWARE = os.environ.get("MICROPYTHON_FIRMWARE")
SERVER = os.environ.get("SANDBOX_KIT_SERVER", "").rstrip("/")
HERE = os.path.dirname(os.path.abspath(__file__))
pytestmark = pytest.mark.skipif(not (PORT and FIRMWARE and SERVER), reason="the board is not set (.env)")


def tool(*args, timeout=180):
    r = subprocess.run([sys.executable, "-m", *args], capture_output=True, text=True, timeout=timeout)
    assert r.returncode == 0, " ".join(args[:4]) + "\n" + r.stdout[-1500:] + r.stderr[-1500:]
    return r.stdout


def mpremote(*args, **o):
    return tool("mpremote", "connect", os.path.realpath(PORT), *args, **o)


def call(method, path, body=None):
    r = urllib.request.Request(SERVER + path, json.dumps(body).encode() if body is not None else None,
                               {"Content-Type": "application/json", "X-CSRF-Token": "test", "User-Agent": "sandbox-kit-python-tests"}, method=method)
    with urllib.request.urlopen(r, timeout=30) as f:
        return f.read().decode()


@pytest.fixture(scope="module")
def board():
    # The same lock as the other projects that share the boards of this PC.
    from pytest_embedded_arduino_cli.device_lock import DeviceLock, DeviceLockInfo
    lock = DeviceLock(DeviceLockInfo(key=PORT, port=PORT, role="micropython"), timeout=600)
    lock.acquire()
    try:
        tool("esptool", "--port", os.path.realpath(PORT), "erase-flash")
        tool("esptool", "--port", os.path.realpath(PORT), "--baud", "460800", "write-flash", "0x1000", FIRMWARE, timeout=300)
        time.sleep(3)
        mpremote("fs", "mkdir", ":lib")
        mpremote("fs", "cp", "-r", os.path.join(HERE, "../../mpy/sandbox_kit"), ":lib/")
        yield
        tool("esptool", "--port", os.path.realpath(PORT), "erase-flash")
    finally:
        lock.release()


class Running:
    """The program on the board, and the lines it prints."""

    def __init__(self):
        # A real restart, as when the power comes back: soft-reset keeps the memory of the run before.
        mpremote("reset")
        time.sleep(3)
        self.process = subprocess.Popen([sys.executable, "-m", "mpremote", "connect", os.path.realpath(PORT), "run", os.path.join(HERE, "device_main.py")],
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.lines = Queue()
        threading.Thread(target=lambda: [self.lines.put(x.strip()) for x in self.process.stdout], daemon=True).start()

    def expect(self, pattern, seconds):
        end, seen = time.time() + seconds, []
        while time.time() < end:
            try:
                line = self.lines.get(timeout=0.5)
            except Empty:
                continue
            print(time.strftime("%H:%M:%S"), line)
            seen.append(line)
            m = re.search(pattern, line)
            if m:
                return m
        raise AssertionError("not in %d s: %s; got %s" % (seconds, pattern, seen[-12:]))

    def stop(self):
        self.process.kill()
        self.process.wait()


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_board(board, scheme, tmp_path):
    w = json.loads(call("POST", "/_console/workspaces", {"name": "board test"}))["workspace"]["id"]
    console, api = "/_console/w/" + w, "/v1/w/" + w
    call("POST", console + "/channels", {"name": "room"})
    settings = {"ssid": os.environ["TEST_WIFI_SSID"], "password": os.environ["TEST_WIFI_PASSWORD"], "url": scheme + "://" + SERVER.split("://", 1)[1] + api}
    if scheme == "https":
        settings["ca"] = json.loads(call("GET", api + "/ca"))["certificates"][0]
    (tmp_path / "test.json").write_text(json.dumps(settings))
    mpremote("fs", "cp", str(tmp_path / "test.json"), ":test.json")
    device = lambda tail="": "%s/devices/%s%s" % (console, name, tail)

    run = Running()
    try:
        name = run.expect(r"HELLO (\S+) none esp32", 60).group(1)
        call("POST", device("/state"), {"desired": {"led": "on"}})
        run.expect("LED on", 85)
        run.expect("STATS", 10)
        assert len(json.loads(call("GET", api + "/channels/room/records"))["records"]) == 5
        m = run.expect(r"STATS waiting=(\d+) any=(\d+) free=(\d+)", 10)
        assert int(m.group(1)) < 100, "loop() goes on while it waits"
        started = time.time()
        call("POST", device("/commands"), {"name": "beep", "args": {"ms": 100}})
        run.expect("BEEP 100", 10)
        print("command after %.2f s" % (time.time() - started))
        call("POST", device("/authenticate"), {})
        run.expect("TOKEN saved", 85)
        run.expect("HELLO %s token" % name, 30)
    finally:
        run.stop()
    # Another start: the device token is in NVS.
    run = Running()
    try:
        run.expect("HELLO %s token" % name, 60)
    finally:
        run.stop()
