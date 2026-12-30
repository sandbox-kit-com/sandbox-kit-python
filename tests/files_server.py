"""Hello, sync and files, as the real server does them; and what goes wrong on the way, when asked to."""
import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.requests, self.files, self.keys, self.token, self.tokens = [], {}, {}, None, 0
        self.lose = self.break_off = 0
        self.wait = False
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def url(self):
        return "http://127.0.0.1:%d/v1/w/ws1" % self.server_port


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except ConnectionError:
            self.close_connection = True

    def answer(self, status, body, data=None):
        s = self.server
        data = json.dumps(dict(body, ok=status < 400)).encode() if data is None else data
        if s.lose and self.command == "PUT":
            s.lose -= 1
            self.close_connection = True
            return
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if s.break_off and self.command == "GET":
            s.break_off -= 1
            self.wfile.write(data[:len(data) // 2])
            self.close_connection = True
            return
        self.wfile.write(data)

    def handle_all(self):
        s, u = self.server, urlsplit(self.path)
        path, q = u.path[len("/v1/w/ws1"):], {k: v[0] for k, v in parse_qs(u.query).items()}
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        s.requests.append((self.command, path, q, dict(self.headers.items())))
        if path == "/hello":
            s.tokens += 1
            s.token = "tt_%d" % s.tokens
            return self.answer(200, {"temporary_token": s.token, "device": "cam", "authentication": "none", "epoch_ms": int(time.time() * 1000),
                                     "expires": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() + 3600)), "next_sync": 0 if s.wait else 60})
        token = (self.headers.get("Authorization") or "")[7:]
        if token != "ak_1" and token != s.token:
            return self.answer(401, {"error": "unknown_token", "message": "it ended"})
        if path == "/sync":
            if json.loads(body).get("can_wait"):
                time.sleep(3)
            return self.answer(200, {"next_sync": 0 if s.wait else 60})
        name = path.split("/files", 1)[1][1:]
        show = lambda f: {k: v for k, v in f.items() if k != "data"}
        if self.command == "PUT":
            if len(body) > 262144:
                return self.answer(413, {"error": "too_large", "message": "a file is up to 262144 bytes"})
            key, new = self.headers["Idempotency-Key"], name not in s.files
            if key not in s.keys:
                s.keys[key] = True
                s.files[name] = {"name": name, "version": 1 if new else s.files[name]["version"] + 1, "type": self.headers["Content-Type"], "size": len(body),
                                 "sha256": hashlib.sha256(body).hexdigest(), "meta": json.loads(self.headers.get("X-File-Meta") or "{}"), "data": body}
            return self.answer(201 if new else 200, {"file": show(s.files[name])})
        if not name:
            return self.answer(200, {"files": [show(f) for n, f in sorted(s.files.items()) if n.startswith(q.get("prefix", ""))], "next_cursor": None})
        if name not in s.files:
            return self.answer(404, {"error": "not_found", "message": "no such file: " + name})
        if self.command == "DELETE":
            del s.files[name]
            return self.answer(200, {})
        return self.answer(200, {"file": show(s.files[name])}) if q.get("info") else self.answer(200, None, s.files[name]["data"])

    do_GET = do_POST = do_PUT = do_DELETE = handle_all
