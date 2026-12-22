"""A small server that answers in every way a real one may."""

import socket
import threading
import time


class Server:
    def __init__(self):
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.requests = []  # (connection number, path, headers, body)
        self.connections = 0
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while True:
            c, _ = self.listener.accept()
            self.connections += 1
            threading.Thread(target=self.serve, args=(c, self.connections), daemon=True).start()

    def serve(self, c, number):
        try:
            self.talk(c, number)
        except ConnectionError:
            pass  # the sketch gave the connection up

    def talk(self, c, number):
        f = c.makefile("rb")
        served = 0
        while line := f.readline():
            path = line.split()[1].decode()
            headers = {}
            while (h := f.readline().strip()):
                k, v = h.decode().split(": ", 1)
                headers[k.lower()] = v
            body = f.read(int(headers["content-length"]))
            if path == "/base/drop" and served:
                break  # closes a kept connection without reading this request, as servers do
            self.requests.append((number, path, headers, body))
            served += 1
            if not self.answer(c, path):
                break
        # The makefile shares the socket: both must go for the connection to close.
        f.close()
        c.close()

    def answer(self, c, path):
        ok = b"HTTP/1.1 200 OK\r\n"
        text = b'{"ok":true}'
        plain = ok + b"Content-Length: %d\r\n\r\n" % len(text) + text
        case = path.removeprefix("/base/").removeprefix("channels/")
        if case in ("plain", "drop"):
            c.sendall(plain)
        elif case == "chunked":
            c.sendall(ok + b"Transfer-Encoding: chunked\r\n\r\n")
            for part in (b'{"ok":', b"true,", b'"n":"' + b"y" * 700 + b'"}'):
                c.sendall(b"%x;ext=1\r\n" % len(part) + part[:3])
                time.sleep(0.02)
                c.sendall(part[3:] + b"\r\n")
            c.sendall(b"0\r\nX-Trailer: 1\r\n\r\n")
        elif case == "continue":
            c.sendall(b"HTTP/1.1 100 Continue\r\n\r\n" + plain)
        elif case == "until-close":
            c.sendall(ok + b"\r\n" + text)
            return False
        elif case == "truncated":
            c.sendall(ok + b"Content-Length: 100\r\n\r\n" + text)
            return False
        elif case == "slow":
            time.sleep(1)
            for i in range(len(plain)):
                c.sendall(plain[i:i + 1])
        elif case == "short":
            c.sendall(ok + b"Keep-Alive: timeout=2, max=100\r\nContent-Length: %d\r\n\r\n" % len(text) + text)
        elif case == "busy":
            c.sendall(b"HTTP/1.1 429 Too Many Requests\r\nRetry-After: 30\r\nConnection: close\r\nContent-Length: %d\r\n\r\n" % len(text) + text)
            return False
        elif case == "too-long":
            c.sendall(ok + b"Content-Length: 9000\r\n\r\n" + b"z" * 9000)
        return True
