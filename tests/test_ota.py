"""iot_ota: a program that replaces itself, and every way it goes wrong. On Python, and on MicroPython when
MICROPYTHON is the path of its Unix port."""
import base64
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from sandbox_kit import ed25519

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(HERE), "src")
MICROPYTHON = os.environ.get("MICROPYTHON")
SECRET = bytes(range(32))


def times(n, p):
    q = (0, 1, 1, 0)
    for i in range(n.bit_length() - 1, -1, -1):
        q = ed25519._add(q, q)
        if n >> i & 1:
            q = ed25519._add(q, p)
    return q


def packed(p):
    z = pow(p[2], ed25519._P - 2, ed25519._P)
    x, y = p[0] * z % ed25519._P, p[1] * z % ed25519._P
    return (y | (x & 1) << 255).to_bytes(32, "little")


def sign(secret, message):
    h = hashlib.sha512(secret).digest()
    a = int.from_bytes(h[:32], "little") & (1 << 254) - 8 | 1 << 254
    base = ed25519._point(b"\x58" + b"\x66" * 31)
    public = packed(times(a, base))
    r = int.from_bytes(hashlib.sha512(h[32:] + message).digest(), "little") % ed25519._L
    start = packed(times(r, base))
    k = int.from_bytes(hashlib.sha512(start + public + message).digest(), "little")
    return public, start + ((r + k * a) % ed25519._L).to_bytes(32, "little")


def test_ed25519():
    for n in (0, 1, 111, 112, 127, 128, 300):
        assert ed25519.sha512(b"x" * n) == hashlib.sha512(b"x" * n).digest()
    # RFC 8032, 7.1: tests 1 and 3
    for public, message, signature in (
        ("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", "",
         "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"),
        ("fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025", "af82",
         "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a"),
    ):
        public, message, signature = (bytes.fromhex(x) for x in (public, message, signature))
        assert ed25519.verify(public, signature, message)
        assert not ed25519.verify(public, signature, message + b"x")
        for i in (0, 31, 32, 63):
            bad = bytearray(signature)
            bad[i] ^= 1
            assert not ed25519.verify(public, bytes(bad), message)
    public, signature = sign(SECRET, b"hello")
    assert ed25519.verify(public, signature, b"hello")
    # s + L is another way to write the same signature: only one way is taken.
    s = int.from_bytes(signature[32:], "little") + ed25519._L
    assert not ed25519.verify(public, signature[:32] + s.to_bytes(32, "little"), b"hello")


PUBLIC = base64.b64encode(sign(SECRET, b"")[0]).decode()


class Server:
    """Plays IoT Sandbox Kit: one deployment at a time."""

    def __init__(self):
        self.offer, self.reports, self.downloads, self.syncs, self.wrong, self.waits = None, [], 0, 0, "", {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            running = None

            def log_message(self, *a):
                pass

            def answer(self, body, length=None):
                self.send_response(200)
                self.send_header("Content-Length", str(length or len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                out = {"ok": True, "next_sync": 0.1}
                if self.path.endswith("/hello"):
                    outer.running, outer.greeted = body["firmware_version"], True
                    out.update(device="d1", authentication="none", temporary_token="tt_1", epoch_ms=1797584400000, expires="2026-12-18T09:10:00.000Z")
                else:
                    outer.syncs += 1
                    if outer.greeted:
                        outer.greeted = False
                        outer.waits[outer.running] = "can_wait" in body
                    r = body.get("firmware_status")
                    if r:
                        outer.reports.append((r["status"], r["version"], r["message"]))
                if outer.offer and outer.offer["version"] != outer.running:
                    out["firmware"] = {"update": True, "firmware": outer.offer}
                self.answer(json.dumps(out).encode())

            def do_GET(self):
                assert self.path == "/v1/w/w1/device/firmware?download=1" and self.headers["Authorization"] == "Bearer tt_1"
                outer.downloads += 1
                if outer.wrong == "cut":
                    self.answer(outer.data[:len(outer.data) // 2], len(outer.data))
                    self.close_connection = True
                else:
                    self.answer(outer.data)

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d/v1/w/w1" % self.http.server_port
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def program(self, version, says=None, broken="", public=PUBLIC):
        with open(os.path.join(HERE, "ota_app.py")) as f:
            text = f.read()
        # Long enough for several pieces.
        text += "# padding\n" * 3000
        for k, v in (("VERSION", version), ("BROKEN", broken), ("URL", self.url), ("SAYS", says or version), ("PUBLIC", public)):
            text = text.replace(k, v)
        return text.encode()

    def deploy(self, number, version, data=None, wrong="", **more):
        self.data = data or self.program(version, **more)
        digest = hashlib.sha256(self.data).digest()
        signature = sign(b"another key of 32 bytes ........" if wrong == "signature" else SECRET, digest)[1]
        self.wrong, self.reports, self.downloads = wrong, [], 0
        self.offer = {"deployment": str(number), "version": version, "size": len(self.data), "sha256": hashlib.sha256(b"x").hexdigest() if wrong == "sha" else digest.hex(),
                      "signature": base64.b64encode(sign(SECRET, hashlib.sha256(b"x").digest())[1] if wrong == "sha" else signature).decode()}


class Running:
    """main.py, started again whenever it ends (as a board does; Python on a PC starts itself again)."""

    def __init__(self, folder, python, trial_ms):
        self.folder, self.python = folder, python
        (folder / "main.py").write_text("import sys\nsys.path.append(%r)\nfrom sandbox_kit import iot_ota\niot_ota.run('app', folder=%r, trial_ms=%d)\n" % (SRC, str(folder), trial_ms))
        self.lines, self.stopping = [], False
        self.process = None
        threading.Thread(target=self.go, daemon=True).start()

    def go(self):
        while not self.stopping:
            self.process = subprocess.Popen([*self.python, str(self.folder / "main.py")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            for line in self.process.stdout:
                self.lines.append(line.strip())

    def stop(self):
        self.stopping = True
        self.process.kill()


def until(check, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


@pytest.mark.parametrize("kind", ["python", "micropython"])
def test_ota(tmp_path, kind):
    if kind == "micropython" and not MICROPYTHON:
        pytest.skip("MICROPYTHON is not set")
    server = Server()
    (tmp_path / "app.py").write_bytes(server.program("1.0.0"))
    run = Running(tmp_path, [sys.executable] if kind == "python" else [MICROPYTHON], 3000)
    states = lambda: [r[0] for r in server.reports]
    note = lambda: json.loads((tmp_path / "app_ota.json").read_text())
    try:
        assert until(lambda: server.syncs > 2), run.lines
        server.deploy(1, "1.1.0")
        assert until(lambda: states() == ["downloading", "installing", "done"]), (server.reports, run.lines)
        assert server.running == "1.1.0" and (tmp_path / "app.py").read_bytes() == server.data and not (tmp_path / "app_new.py").exists()
        assert until(lambda: note()["state"] == "reported")
        assert server.waits == {"1.0.0": True, "1.1.0": False}, "on trial the answer is needed at once"
        n = server.syncs
        assert until(lambda: server.syncs > n + 3) and len(server.reports) == 3, "quiet from here"

        def fails(number, version, why, downloads=1, seconds=20, **more):
            server.deploy(number, version, **more)
            assert until(lambda: "failed" in states(), seconds), (version, server.reports, run.lines[-8:])
            assert why in server.reports[-1][2], server.reports
            assert server.downloads == downloads
            n = server.syncs
            assert until(lambda: server.syncs > n + 5) and states().count("failed") == 1 and server.downloads == downloads, "not tried again"
            assert server.running == "1.1.0"

        fails(2, "1.2.0", "the signature", downloads=0, wrong="signature")
        fails(3, "1.2.0", "SHA-256", wrong="sha")
        fails(4, "1.2.0", "not a Python program", data=b"\xe9\0\0\0" * 3000)
        fails(5, "1.2.0", "ValueError", broken="raise ValueError('broken')")
        fails(6, "1.2.0", "it ended", data=b"print('nothing')\n")
        fails(7, "1.2.0", "restarted before", broken="import os\nraise SystemExit")
        fails(8, "1.2.0", "says it is 1.1.0, not 1.2.0", says="1.1.0")
        if kind == "python":  # the MicroPython of a PC has no timer
            fails(9, "1.2.0", "did not reach the server in time", broken="time.sleep(60)")
        # Cut on the way: not the fault of the program. Tried again later, and another one at once.
        server.deploy(10, "1.2.0", wrong="cut")
        assert until(lambda: server.downloads == 1)
        n = server.syncs
        assert until(lambda: server.syncs > n + 5) and states() == ["downloading"] and server.downloads == 1
        assert not (tmp_path / "app_new.py").exists()
        server.deploy(11, "1.3.0")
        assert until(lambda: "done" in states()), (server.reports, run.lines[-8:])
        assert server.running == "1.3.0"
    finally:
        run.stop()
    errors = [x for x in run.lines if x.startswith("ERROR")]
    assert len(errors) == 4 and "the download did not finish" in errors[-1], errors


@pytest.mark.parametrize("at", ["before", "removed", "after"])
def test_power_lost_while_it_takes_its_place(tmp_path, at):
    """state "kept", and the files as they may be."""
    from sandbox_kit.iot_ota import Program
    (tmp_path / "app_ota.json").write_text(json.dumps({"state": "kept", "deployment": "1", "version": "2"}))
    if at != "removed":
        (tmp_path / "app.py").write_text("print('2')" if at == "after" else "print('1')")
    if at != "after":
        (tmp_path / "app_new.py").write_text("print('2')")
    p = Program("app", str(tmp_path))
    p.start()
    assert p.state == "done" and (tmp_path / "app.py").read_text() == "print('2')" and not (tmp_path / "app_new.py").exists()
