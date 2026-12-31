"""iot_key: hello signed with a key. On Python, and on MicroPython when MICROPYTHON is the path of its Unix port."""
import json
import os
import shutil
import stat
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from sandbox_kit.iot import Device
from sandbox_kit.iot_certificate import CertifiedKey
from sandbox_kit.iot_key import Key

URL = os.environ.get("SANDBOX_KIT_URL")
HERE = os.path.dirname(os.path.abspath(__file__))
MICROPYTHON = os.environ.get("MICROPYTHON")
RUNTIMES = [sys.executable, pytest.param(MICROPYTHON, marks=pytest.mark.skipif(not MICROPYTHON, reason="MICROPYTHON is not set"))]
runtimes = pytest.mark.parametrize("runtime", RUNTIMES, ids=("python", "micropython"))


def run(runtime, script, *args, **o):
    r = subprocess.run([runtime, os.path.join(HERE, script), *args], capture_output=True, text=True, timeout=90, **o)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.splitlines()


@runtimes
def test_signature(runtime, tmp_path):
    path = str(tmp_path / "key.pem")
    lines = run(runtime, "key_check.py", path)
    assert lines[0] == "60fed4ba255a9d31c961eb74c6356d68c049b8923b61fa6ce669622e60f29fb67903fe1008b8bc99a41ae9e95628bc64f2f1b20c2d7e9f5177a3c294d4462299"
    two, three, minus = lines[1:4]
    assert minus == "6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296b01cbd1c01e58065711814b583f061e9d431cca994cea1313449bf97c840ae0a"
    assert two.startswith("7cf27b188d034f7e8a52380304b51ac3c08969e277f21b35a60b48fc47669978")
    assert three.startswith("5ecbe4d1a6330a44c8f7ef951d4bf165e6c6b721efada985fb41661bc6e7fd6c")
    assert lines[6] == "key.pem.bad is not a private key (PEM, P-256)"
    if not shutil.which("openssl"):
        pytest.skip("openssl is not here")
    # Somebody else reads the keys and takes the signature.
    (tmp_path / "sig").write_bytes(bytes.fromhex(lines[5]))
    (tmp_path / "text").write_bytes(b"hello")
    ssl = lambda *a: subprocess.run(["openssl", *a], capture_output=True, text=True, cwd=str(tmp_path))
    assert ssl("dgst", "-sha256", "-verify", "key.pem.pub", "-signature", "sig", "text").stdout == "Verified OK\n"
    assert ssl("pkey", "-in", "key.pem", "-pubout").stdout == (tmp_path / "key.pem.pub").read_text()
    r = ssl("req", "-in", "key.pem.csr", "-noout", "-verify", "-subject")
    assert r.returncode == 0 and "OK" in r.stdout + r.stderr and "lamp" in r.stdout, r
    # And a key made by somebody else is read here.
    ssl("ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", "other.pem")
    assert Key(str(tmp_path / "other.pem")).public_key == ssl("pkey", "-in", "other.pem", "-pubout").stdout


@pytest.mark.skipif(os.name == "nt", reason="no modes there")
def test_only_for_its_owner(tmp_path):
    path = tmp_path / "key.pem"
    Key(str(path)).fingerprint
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_refusals(tmp_path):
    """The time is asked for first; a replay is signed again; an unknown key is introduced; a wrong time is asked again."""
    seen = []
    unauthorized = lambda why: (401, {"ok": False, "error": "bad_signature", "message": why})
    good = (200, {"ok": True, "device": "lamp", "authentication": "none", "temporary_token": "t", "epoch_ms": 1800000000000, "expires": "2027-01-15T09:00:00.000Z", "next_sync": 60})
    answers = [unauthorized("this signature was already used (replay)"), unauthorized("no registered certificate or key"), good,
               unauthorized("the time is too far off"), good]

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def answer(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen.append((self.path, dict(self.headers), json.loads(body or b"{}")))
            status, j = (200, {"epoch_ms": 1800000000000}) if self.path == "/v1/time" else answers.pop(0)
            out = json.dumps(j).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        do_GET = do_POST = answer

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    device = Device("http://127.0.0.1:%d/v1/w/w1" % server.server_port, hardware_id="lamp-1", key=Key(str(tmp_path / "key.pem")))
    errors, hellos = [], []
    device.on_error(lambda e: errors.append(e.message))
    device.on_hello(hellos.append)

    def until(count):
        end = time.time() + 10
        while len(hellos) < count and time.time() < end:
            device.loop()
            time.sleep(0.002)
        assert len(hellos) == count, (errors, seen)

    device.start()
    until(1)
    assert [s[0] for s in seen] == ["/v1/time"] + ["/v1/w/w1/hello"] * 3
    signed, again, told = seen[1], seen[2], seen[3]
    assert "X-Signature" in signed[1] and "public_key" not in signed[2] and "Idempotency-Key" not in signed[1]
    assert signed[1]["X-Signature"] != again[1]["X-Signature"]
    assert "X-Signature" not in told[1] and "BEGIN PUBLIC KEY" in told[2]["public_key"] and told[1]["Idempotency-Key"]
    assert errors == []
    device.set_device_token(None)  # says hello again
    device._not_before = 0
    end = time.time() + 10
    while not errors and time.time() < end:
        device.loop()
    assert errors == ["the time is too far off"]
    device._not_before = device._next_at = 0
    until(2)
    assert [s[0] for s in seen[4:]] == ["/v1/w/w1/hello", "/v1/time", "/v1/w/w1/hello"]
    server.shutdown()


# Made for this test: good from 2026-01-01 to 2027-01-01.
CERTIFICATE = """-----BEGIN CERTIFICATE-----
MIIBdDCCARmgAwIBAgIUb8gk8m1jnN+yJO7P1m9krxoY63QwCgYIKoZIzj0EAwIw
DzENMAsGA1UEAwwEbGFtcDAeFw0yNjAxMDEwMDAwMDBaFw0yNzAxMDEwMDAwMDBa
MA8xDTALBgNVBAMMBGxhbXAwWTATBgcqhkjOPQIBBggqhkjOPQMBBwNCAAQG+Qei
Psw9Ir4W/tcHddhsq4JmuTA/nXa3dvu5iORm7CI2dwXlUSZMCVvfsJRrPFix8/C7
oEhUdAOeAbSyyBnWo1MwUTAdBgNVHQ4EFgQUzd2vKRJ0qOtlTJX6xuxEUFtWXZ0w
HwYDVR0jBBgwFoAUzd2vKRJ0qOtlTJX6xuxEUFtWXZ0wDwYDVR0TAQH/BAUwAwEB
/zAKBggqhkjOPQQDAgNJADBGAiEAtVBYz9tqTHzFW4rTQ18NLE1VSJgQK/AiHJNk
+23pXQcCIQDqv3NhmqVx0UOYHa9TkqDuGBgG6xJs+FoLqR7jzAvytA==
-----END CERTIFICATE-----
"""


@pytest.mark.parametrize("day, kept, refuse, shown, asked", [
    (1769904000, "", "", ["Key", "Cert"], 1),  # 2026-02-01: asked for once
    (1785542400, CERTIFICATE, "", ["Cert", "Cert"], 0),  # 2026-08-01
    (1789430400, CERTIFICATE, "", ["Cert", "Cert"], 2),  # 2026-09-15: after two thirds (this server gives the same again)
    (1801440000, CERTIFICATE, "", ["Key", "Key"], 2),  # 2027-02-01: ended
    (1769904000, CERTIFICATE, "the certificate or key is revoked", ["Cert", "Key", "Cert", "Key"], 2),
    (1769904000, CERTIFICATE[:200], "", ["Key", "Cert"], 1),
], ids=("first", "kept", "renewed", "ended", "revoked", "cut"))
def test_certificate(tmp_path, day, kept, refuse, shown, asked):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def answer(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            status, j = 200, {"ok": True, "epoch_ms": day * 1000}
            if self.path.endswith("/hello"):
                seen.append("Cert" if self.headers["X-Device-Cert"] else "Key")
                if refuse and seen[-1] == "Cert":
                    status, j = 401, {"error": "bad_signature", "message": refuse}
                else:
                    j.update(device="lamp", authentication="key", temporary_token="t", expires="2030-01-01T00:00:00.000Z", next_sync=60)
            elif self.path.endswith("/device/certificate"):
                assert self.headers["Authorization"] == "Bearer t"
                seen.append("asked")
                status, j = 201, {"certificate": CERTIFICATE}
            out = json.dumps(j).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        do_GET = do_POST = answer

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    if kept:
        (tmp_path / "key.crt").write_text(kept)
    key = CertifiedKey(str(tmp_path / "key.pem"), str(tmp_path / "key.crt"))
    device = Device("http://127.0.0.1:%d/v1/w/w1" % server.server_port, hardware_id="lamp-1", key=key)
    errors, hellos = [], []
    device.on_error(lambda e: errors.append(str(e)))
    device.on_hello(hellos.append)
    device.start()
    for count in (1, 2):
        end = time.time() + 10
        while len(hellos) < count and time.time() < end:
            device.loop()
            time.sleep(0.002)
        device.set_device_token(None)  # says hello again
        device._not_before = 0
    server.shutdown()
    assert (len(hellos), errors) == (2, [])
    assert [s for s in seen if s != "asked"] == shown and seen.count("asked") == asked
    assert (tmp_path / "key.crt").read_text() == CERTIFICATE


@pytest.mark.skipif(not (URL and os.environ.get("SANDBOX_KIT_CONSOLE")), reason="SANDBOX_KIT_URL and SANDBOX_KIT_CONSOLE are not set")
@runtimes
def test_live(runtime, tmp_path):
    def screen(method, path, body=None):
        r = urllib.request.Request(URL.replace("/v1/w/", "/_console/w/") + path, json.dumps(body or {}).encode(),
                                   {"Content-Type": "application/json", "X-CSRF-Token": "test", "User-Agent": "sandbox-kit-python-tests"}, method=method)
        with urllib.request.urlopen(r, timeout=30) as f:
            return json.loads(f.read())

    hardware, path = "key-%d" % time.time_ns(), str(tmp_path / "key.pem")
    # Pairing: identified only, until somebody adds authentication on the screen.
    p = subprocess.Popen([runtime, os.path.join(HERE, "key_live.py"), URL, hardware, path, "-"], stdout=subprocess.PIPE, text=True,
                         env=dict(os.environ, PYTHONUNBUFFERED="1"))
    first = p.stdout.readline().split()
    assert first[0] == "HELLO" and first[2] == "none", first
    screen("POST", "/devices/%s/authenticate" % first[1])
    rest = p.communicate(timeout=60)[0].splitlines()
    assert "HELLO %s key" % first[1] in rest and rest[-1] == "END key", rest
    # Started again with the same key.
    assert run(runtime, "key_live.py", URL, hardware, path, "-") == ["HELLO %s key" % first[1], "END key"]
    # With a certificate: asked for once, shown after that; revoked, the key opens the way to another.
    crt = tmp_path / "key.crt"
    certified = lambda: run(runtime, "key_live.py", URL, hardware, path, "-", str(crt))
    assert certified() == ["HELLO %s key" % first[1], "END key not shown"]
    one = crt.read_text()
    assert certified() == ["HELLO %s key" % first[1], "END key shown"] and crt.read_text() == one
    with urllib.request.urlopen(URL.replace("/v1/w/", "/_console/w/") + "/certificates", timeout=30) as f:
        listed = [c for c in json.loads(f.read())["certificates"] if c["kind"] == "certificate" and c["device"] == first[1]]
    assert len(listed) == 1
    screen("POST", "/certificates/%s/revoke" % listed[0]["fingerprint"])
    assert certified() == ["HELLO %s key" % first[1], "END key not shown"] and crt.read_text() != one
    # Another key with the same hardware ID is not taken for it.
    other = run(runtime, "key_live.py", URL, hardware, path + "2", "-")
    assert other[0].startswith("ERROR 401") and other[-1] == "END None", other
    # Its key was lost: handed over again, it comes back with a device token.
    screen("POST", "/devices/%s/redeliver" % first[1])
    back = run(runtime, "key_live.py", URL, hardware, path + "2", "-")
    assert back[-1] == "END token" and "HELLO %s token" % first[1] in back, back
    # Provisioning with a key: authenticated at once.
    profile = "py-%d" % time.time_ns()
    screen("POST", "/profiles", {"name": profile})
    token = screen("POST", "/profiles/%s/provisioning" % profile, {"provisioning": True})["profile"]["provisioning_token"]
    lines = run(runtime, "key_live.py", URL, hardware + "-p", path + "3", token)
    assert lines[-1] == "END key" and not [x for x in lines if x.startswith("ERROR")], lines
