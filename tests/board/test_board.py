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
from sandbox_kit.iot import Device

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
        mpremote("fs", "cp", os.path.join(HERE, "join.py"), ":join.py")
        yield
        tool("esptool", "--port", os.path.realpath(PORT), "erase-flash")
    finally:
        lock.release()


class Running:
    """The program on the board, and the lines it prints."""

    def __init__(self, program):
        # A real restart, as when the power comes back: soft-reset keeps the memory of the run before.
        mpremote("reset")
        time.sleep(3)
        self.process = subprocess.Popen([sys.executable, "-m", "mpremote", "connect", os.path.realpath(PORT), "run", os.path.join(HERE, program)],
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


def workspace():
    """The paths of a new workspace with a channel: (console, API)."""
    w = json.loads(call("POST", "/_console/workspaces", {"name": "board test"}))["workspace"]["id"]
    call("POST", "/_console/w/" + w + "/channels", {"name": "room"})
    return "/_console/w/" + w, "/v1/w/" + w


def configure(tmp_path, scheme, api, **more):
    settings = {"ssid": os.environ["TEST_WIFI_SSID"], "password": os.environ["TEST_WIFI_PASSWORD"], "url": scheme + "://" + SERVER.split("://", 1)[1] + api}
    if scheme == "https":
        settings["ca"] = json.loads(call("GET", api + "/ca"))["certificates"][0]
    settings.update(more)
    (tmp_path / "test.json").write_text(json.dumps(settings))
    mpremote("fs", "cp", str(tmp_path / "test.json"), ":test.json")


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_board(board, scheme, tmp_path):
    console, api = workspace()
    configure(tmp_path, scheme, api)
    device = lambda tail="": "%s/devices/%s%s" % (console, name, tail)

    run = Running("device_main.py")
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
    run = Running("device_main.py")
    try:
        run.expect("HELLO %s token" % name, 60)
    finally:
        run.stop()


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_files(board, scheme, tmp_path):
    console, api = workspace()
    configure(tmp_path, scheme, api)
    run = Running("files_main.py")
    try:
        name = run.expect(r"HELLO (\S+)", 60).group(1)
        for version in ("5", "10"):
            call("POST", "%s/devices/%s/commands" % (console, name), {"name": "photo"})
            assert int(run.expect(r"PUT %s 30000 (\d+) ms" % version, 120).group(1)) < 20000, "the memory was full, and the Wi-Fi stood still"
            run.expect("GET True", 30)
            result = lambda: json.loads(call("GET", "%s/devices/%s/commands" % (console, name)))["commands"][0]
            end = time.time() + 30
            while result()["status"] != "done" and time.time() < end:
                time.sleep(0.5)
            assert result()["result"] == {"version": int(version), "same": True}
    finally:
        run.stop()


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_app(board, scheme, tmp_path):
    """The board is the app; the device runs here."""
    console, api = workspace()
    key = json.loads(call("POST", console + "/api-keys", {"name": "app", "read": True, "send": True, "control": True}))["api_key"]
    device = Device(SERVER + api, hardware_id="pc-%d" % time.time(), hardware="python")
    device.on_desired(lambda s: device.report({"led": s["led"]}) if "led" in s else None)
    device.on_command("beep", lambda args: {"beeped": args["ms"]})
    device.start()
    device.flush()
    t = threading.Thread(target=device.run_forever, daemon=True)
    t.start()
    configure(tmp_path, scheme, api, key=key.get("key") or key.get("token"), device=device.name)
    run = Running("app_main.py")
    try:
        run.expect("STATE None", 60)
        device.send("room", {"n": 7})
        run.expect("RECORD 7", 60)
        run.expect("ASKED", 40)
        run.expect("RESULT done 100", 85)
        run.expect("END", 20)
    finally:
        run.stop()
        device.stop()
    assert device.reported == {"led": "on"}


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_key(board, scheme, tmp_path):
    """Hello signed with a key made on the board, also after a restart."""
    console, api = workspace()
    configure(tmp_path, scheme, api)
    subprocess.run([sys.executable, "-m", "mpremote", "connect", os.path.realpath(PORT), "fs", "rm", ":sandbox_kit_key.pem"], capture_output=True)
    run = Running("key_main.py")
    try:
        name = run.expect(r"HELLO (\S+) none", 60).group(1)
        call("POST", "%s/devices/%s/authenticate" % (console, name), {})
        run.expect("HELLO %s key" % name, 85)
        run.expect("LONGEST", 10)
    finally:
        run.stop()
    run = Running("key_main.py")
    try:
        run.expect("HELLO %s key" % name, 60)
    finally:
        run.stop()


class Serial:
    """The board running by itself: main.py starts at every restart."""

    def __init__(self):
        import serial
        self.port = serial.Serial(os.path.realpath(PORT), 115200, timeout=0.5)
        self.port.dtr = self.port.rts = False
        self.seen = []

    def expect(self, pattern, seconds):
        end, start = time.time() + seconds, len(self.seen)
        while time.time() < end:
            line = self.port.readline().decode(errors="replace").strip()
            if not line:
                continue
            print(time.strftime("%H:%M:%S"), line)
            self.seen.append(line)
            m = re.search(pattern, line)
            if m:
                return m
        raise AssertionError("not in %d s: %s; got %s" % (seconds, pattern, self.seen[start:][-12:]))

    def restart(self):
        self.port.rts = True
        time.sleep(0.1)
        self.port.rts = False


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_ota(board, scheme, tmp_path):
    """app.py replaces itself, and comes back from what does not work."""
    console, api = workspace()
    configure(tmp_path, scheme, api, key=json.loads(call("GET", console + "/firmware"))["public_key"])
    with open(os.path.join(HERE, "ota_app.py")) as f:
        source = f.read()
    program = lambda version, broken="": (source.replace("BROKEN", broken).replace("VERSION", version) + "# padding\n" * 2000).encode()

    def deploy(version, data):
        r = urllib.request.Request(SERVER + console + "/firmware?name=app&hardware=esp32&version=" + version, data,
                                   {"Content-Type": "application/octet-stream", "X-CSRF-Token": "test", "User-Agent": "sandbox-kit-python-tests"})
        with urllib.request.urlopen(r, timeout=30) as f:
            number = json.loads(f.read())["firmware"]["id"]
        call("POST", console + "/deployments", {"firmware": number, "target_kind": "all"})

    def status(want, version, seconds=60):
        end = time.time() + seconds
        while time.time() < end:
            s = json.loads(call("GET", console + "/devices/" + name))
            if s["firmware"] and (s["firmware"]["status"], s["firmware"]["version"]) == (want, version):
                return s["firmware"]["message"], s["device"]["firmware_version"]
            time.sleep(1)
        raise AssertionError("not %s %s: %s" % (want, version, s["firmware"]))

    (tmp_path / "app.py").write_bytes(program("1.0.0"))
    for old in ("app_new.py", "app_ota.json"):
        subprocess.run([sys.executable, "-m", "mpremote", "connect", os.path.realpath(PORT), "fs", "rm", ":" + old], capture_output=True)
    mpremote("fs", "cp", str(tmp_path / "app.py"), ":app.py")
    mpremote("fs", "cp", os.path.join(HERE, "ota_main.py"), ":main.py")
    line = Serial()
    try:
        line.restart()
        line.expect("^APP 1.0.0", 60)
        name = line.expect(r"^HELLO (\S+) False", 60).group(1)
        deploy("1.1.0", program("1.1.0"))
        line.expect("^OFFER 1.1.0", 90)
        started = time.time()
        line.expect("^RESTARTING", 60)
        print("taken in %.1f s" % (time.time() - started))
        line.expect("^APP 1.1.0", 60)
        line.expect("^HELLO %s True" % name, 60)
        assert status("done", "1.1.0") == ("", "1.1.0")

        deploy("1.2.0", program("1.2.0", "raise ValueError('broken')"))
        line.expect("^APP 1.2.0", 120)
        line.expect("^APP 1.1.0", 60)
        message, runs = status("failed", "1.2.0")
        assert "broken" in message and runs == "1.1.0"

        deploy("1.3.0", program("1.3.0", "while True: sleep_ms(100)"))
        line.expect("^APP 1.3.0", 120)
        line.expect("^APP 1.1.0", 100)
        message, runs = status("failed", "1.3.0")
        assert "did not reach the server in time" in message and runs == "1.1.0"
    finally:
        line.port.close()
        subprocess.run([sys.executable, "-m", "mpremote", "connect", os.path.realpath(PORT), "fs", "rm", ":main.py"], capture_output=True)
