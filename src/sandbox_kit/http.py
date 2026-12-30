"""One HTTP request at a time, without holding up the program: poll() goes on with what has arrived
and returns at once. Only connecting (and the TLS handshake) blocks."""

import gc
import json
import socket

try:
    import ssl
except ImportError:
    ssl = None

from . import platform

BUSY, DONE, FAILED = 1, 2, 3
_WAIT = (11, 35, 10035, 115, 119, 116)  # EAGAIN and the like, on the systems this runs on


class Error(Exception):
    """status (0 when no answer came), code, message, and the seconds to wait before trying again, if told."""

    def __init__(self, status, code, message, retry_after=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.retry_after = retry_after

    def __str__(self):
        return "%s %s: %s" % (self.status, self.code, self.message)


def split_url(url):
    """(tls, host, port, path) of "https://host[:port]/path"."""
    tls = url.startswith("https://")
    if not tls and not url.startswith("http://"):
        raise ValueError("a URL starts with http:// or https://")
    host, _, path = url[8 if tls else 7:].partition("/")
    host, _, port = host.partition(":")
    if not host:
        raise ValueError("no host in " + url)
    return tls, host, int(port) if port else (443 if tls else 80), "/" + path.strip("/") if path else ""


class Http:
    def __init__(self, url, ca=None, verify=True, timeout=10, max_answer=None):
        self.tls, self.host, self.port, self.base = split_url(url)
        self.ca = ca
        self.verify = verify
        self.timeout = timeout
        self.max_answer = max_answer
        self.clock = platform.Clock()
        self.status = 0
        self.answer = b""
        self.retry_after = None
        self.error = ""
        self._sock = None
        self._state = FAILED
        self._keep_until = 0

    def post(self, path, body, token=None, key=None, headers=""):
        return self.request("POST", path, body, token, key, None, headers)

    def request(self, method, path, body=None, token=None, key=None, sink=None, headers=""):
        """Starts a request. False when the server could not be reached (see error). sink(data) takes the
        body of a 200 as it arrives, a few KB at each poll(); it returns False to give up. headers: more of
        them, each with its line end."""
        self._sink = sink
        body = body.encode() if body is not None else b""
        head = "%s %s%s HTTP/1.1\r\nHost: %s%s\r\nUser-Agent: sandbox-kit-python\r\n" % (
            method, self.base, path, self.host, "" if self.port in (80, 443) else ":%d" % self.port)
        if method != "GET":
            head += "Content-Type: application/json\r\nContent-Length: %d\r\n" % len(body)
        if token:
            head += "Authorization: Bearer %s\r\n" % token
        if key:
            head += "Idempotency-Key: %s\r\n" % key
        self._request = (head + headers + "\r\n").encode() + body
        # The server closes a connection nobody uses, and that is not always noticed here.
        reused = self._sock is not None and self.clock() < self._keep_until
        return self._transmit(reused)

    def _transmit(self, reused):
        self.status, self.answer, self.retry_after, self.error = 0, b"", None, ""
        self._reused = reused
        self._buffer = b""
        self._headers = False
        self._left = None  # bytes of the body to come; None: until the connection closes
        self._chunked = False
        self._line = False
        self._keep = True
        self._keep_ms = 4000
        self._parts = []
        self._size = 0
        self._state = FAILED
        try:
            if not reused:
                self._close()
                self._connect()
            if callable(self._request):
                self._request()  # it sends by itself, in pieces (iot_files)
            else:
                self._send(self._request)
        except (OSError, ValueError) as e:
            self._close()
            if reused:
                return self._transmit(False)
            self.error = "could not connect: %s" % (e,)
            return False
        self._state = BUSY
        return True

    def _connect(self):
        info = socket.getaddrinfo(self.host, self.port, 0, socket.SOCK_STREAM)[0]
        sock = socket.socket(info[0], socket.SOCK_STREAM)
        try:
            sock.settimeout(self.timeout)
            sock.connect(info[-1])
            self._raw = sock
            if self.tls:
                sock = self._wrap(sock)
                # At once: what is allocated next, and stays, would keep the memory taken for the handshake.
                platform.tidy()
        except Exception:
            sock.close()
            raise
        self._sock = sock

    def _wrap(self, sock):
        if ssl is None:
            raise OSError("this firmware has no TLS: use http://")
        gc.collect()  # TLS needs tens of KB in large pieces, which is much on a board
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        if not self.verify:
            if hasattr(context, "check_hostname"):
                context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        elif self.ca:
            if not platform.clock_is_set():
                self._ask_time()
            context.verify_mode = ssl.CERT_REQUIRED
            context.load_verify_locations(cadata=self.ca)
        elif hasattr(context, "load_default_certs"):
            context.load_default_certs()
        else:
            raise ValueError("https:// needs ca= (the server's CA certificate) or verify=False")
        return context.wrap_socket(sock, server_hostname=self.host)

    def _ask_time(self):
        """Sets the board's clock from the server, over http:// (it cannot check https:// yet). Someone in
        between could lie about the time, but still has no valid certificate to show."""
        http = Http("http://" + self.host, timeout=self.timeout)
        ok, end = http.request("GET", "/v1/time"), self.clock() + 10000
        while ok and http.poll() == BUSY and self.clock() < end:
            platform.time.sleep_ms(10)
        if http.status == 200:
            platform.set_clock(json.loads(http.answer)["epoch"])
        http.cut()

    def _send(self, data):
        write = getattr(self._sock, "sendall", None) or self._sock.write
        self._sock.setblocking(True)
        # MicroPython's TLS sockets have no settimeout(); the socket under them does.
        getattr(self._sock, "settimeout", self._raw.settimeout)(self.timeout)
        write(data)
        self._sock.setblocking(False)

    def _read(self):
        """Some bytes, b"" at the end of the connection, or None when nothing has arrived."""
        read = getattr(self._sock, "recv", None) or self._sock.read
        try:
            return read(1024)
        except OSError as e:
            code = e.errno if getattr(e, "errno", None) is not None else (e.args[0] if e.args else 0)
            if code in _WAIT or (ssl and isinstance(e, getattr(ssl, "SSLWantReadError", ()))):
                return None
            return b""

    def poll(self):
        self._given = 0
        while self._state == BUSY and self._given < 4096:
            data = self._read()
            if data is None:
                break
            if data == b"":
                if self._reused and not self._headers and not self._buffer:
                    # Closed without reading this request: once more on a new connection.
                    return BUSY if self._transmit(False) else FAILED
                if self._headers and self._left is None and not self._chunked:
                    self._keep = False
                    return self._finish()
                return self._fail("the connection was lost")
            self._buffer += data
            self._parse()
        return self._state

    def _parse(self):
        while self._state == BUSY:
            if not self._headers:
                end = self._buffer.find(b"\r\n\r\n")
                if end < 0:
                    return
                lines = self._buffer[:end].decode().split("\r\n")
                self._buffer = self._buffer[end + 4:]
                try:
                    self.status = int(lines[0].split(" ")[1])
                except (IndexError, ValueError):
                    self._fail("not HTTP")
                    return
                if self.status < 200:
                    continue  # 100 Continue: the answer follows
                self._headers = True
                self._take_headers(lines[1:])
                if self._state != BUSY:
                    return
            if self._chunked and self._left is None:
                if self._line:
                    if len(self._buffer) < 2:
                        return
                    self._buffer = self._buffer[2:]
                    self._line = False
                end = self._buffer.find(b"\r\n")
                if end < 0:
                    return
                self._left = int(self._buffer[:end].split(b";")[0], 16)
                if self._left == 0:
                    if self._buffer.find(b"\r\n\r\n", end) < 0:
                        self._left = None  # the trailer is not here yet
                        return
                    self._buffer = b""
                    self._finish()
                    return
                self._buffer = self._buffer[end + 2:]
            need = self._left
            take = self._buffer if need is None else self._buffer[:need]
            self._buffer = self._buffer[len(take):]
            if self._sink and self.status == 200:
                self._given += len(take)
                if take and not self._sink(take):
                    self._fail("given up")
                    return
            else:
                self._parts.append(take)
                self._size += len(take)
            if self.max_answer and self._size > self.max_answer:
                self._fail("the answer is too long")
                return
            if need is None:
                return
            self._left -= len(take)
            if self._left > 0:
                return
            if not self._chunked:
                self._finish()
                return
            self._left = None  # the line end after it is skipped before the next size
            self._line = True

    def _take_headers(self, lines):
        for line in lines:
            name, _, value = line.partition(":")
            name, value = name.lower(), value.strip()
            if name == "content-length":
                self._left = int(value)
            elif name == "transfer-encoding":
                self._chunked = "chunked" in value.lower()
            elif name == "connection":
                self._keep = "close" not in value.lower()
            elif name == "retry-after":
                self.retry_after = int(value) if value.isdigit() else None
            elif name == "keep-alive" and "timeout=" in value:
                seconds = value.split("timeout=")[1].split(",")[0]
                if seconds.isdigit():
                    self._keep_ms = max(0, int(seconds) - 1) * 1000  # a second less, for the way there
        if self._chunked:
            self._left = None
        elif self._left == 0:
            self._finish()

    def _finish(self):
        self.answer = b"".join(self._parts)
        self._parts = []
        self._request = b""
        platform.tidy()  # before the answer is read, and what stays of it is kept
        self._keep_until = self.clock() + self._keep_ms
        if not self._keep:
            self._close()
        self._state = DONE
        return DONE

    def _fail(self, why):
        self.cut()
        self.error = why
        self._state = FAILED
        return FAILED

    def cut(self):
        """Gives up the request on its way."""
        self._close()
        self._state = FAILED

    def _close(self):
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
