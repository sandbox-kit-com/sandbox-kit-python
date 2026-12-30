import json
import os
import subprocess
import sys

import pytest
from files_server import Server
from sandbox_kit.http import Error
from sandbox_kit.iot import Device
from sandbox_kit.iot_app import App
from sandbox_kit.iot_files import Files, _ascii
from test_live import KEY, URL

MAIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "files_main.py")


@pytest.fixture
def server():
    s = Server()
    yield s
    s.shutdown()
    s.server_close()


def of_device(server):
    device = Device(server.url, hardware_id="cam")
    device.start()
    return Files(device)


def of_app(server):
    return Files(App(server.url, key="ak_1", sleep_ms=lambda ms: None if ms > 100 else __import__("time").sleep(ms / 1000)))


def test_all(server):
    server.wait = True
    r = subprocess.run([sys.executable, MAIN, server.url, "cam1"], capture_output=True, text=True, timeout=60, env=dict(os.environ, SANDBOX_KIT_KEY="ak_1"))
    assert r.returncode == 0 and r.stdout.endswith("PASSED\n"), r.stdout + r.stderr


@pytest.mark.skipif(not (URL and KEY), reason="SANDBOX_KIT_URL and SANDBOX_KIT_KEY are not set")
def test_live():
    r = subprocess.run([sys.executable, MAIN, URL, "py-files-%d" % os.getpid(), "live"], capture_output=True, text=True, timeout=200)
    assert r.returncode == 0 and r.stdout.endswith("PASSED\n"), r.stdout + r.stderr


@pytest.mark.parametrize("of", [of_device, of_app])
def test_lost_answer(server, of):
    server.lose = 1
    assert of(server).put("a.txt", "x" * 9000)["version"] == 1
    keys = [h["Idempotency-Key"] for method, _, _, h in server.requests if method == "PUT"]
    assert len(keys) == 2 and keys[0] == keys[1]


def test_an_open_file_is_sent_again_from_its_start(server, tmp_path):
    (tmp_path / "a").write_bytes(b"0123456789" * 2000)
    server.lose = 1
    with open(tmp_path / "a", "rb") as f:
        f.read(3)
        of_app(server).put("a", f)
    assert server.files["a"]["data"] == b"0123456789" * 2000


def test_broken_off(server):
    files = of_app(server)
    files.put("a", b"0123456789" * 2000)
    server.break_off = 1
    assert files.get("a") == b"0123456789" * 2000, "from the beginning again"
    server.break_off = 1
    got = []
    with pytest.raises(Error):
        files.get("a", write=got.append)
    assert sum(map(len, got)) == 10000, "what was handed over is not handed over twice"


def test_token_ended(server):
    files = of_device(server)
    files.put("a", "1")
    server.token = "another"
    assert files.put("a", "2")["version"] == 2
    assert server.tokens == 2


def test_from_a_command(server):
    device = Device(server.url, hardware_id="cam")
    files = Files(device)
    device.on_hello(lambda name: files.put(name + "/start.txt", "x"))
    device.start()
    while "cam/start.txt" not in server.files:
        device.loop()
    assert device.flush(5000) and server.tokens == 1


def test_not_possible(server):
    with pytest.raises(Error) as e:
        Files(Device(server.url, hardware_id="cam")).put("a", "x")
    assert e.value.code == "stopped"
    for name in ("", "a b", "写真.jpg", "a?x=1"):
        with pytest.raises(ValueError):
            of_app(server).get(name)


def test_meta_in_a_header():
    text = '{"place": "店😀é"}'
    assert _ascii(text).isascii() and json.loads(_ascii(text)) == json.loads(text)
