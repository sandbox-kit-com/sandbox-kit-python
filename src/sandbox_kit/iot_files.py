"""IoT Sandbox Kit: files, for what is larger than a value (a waveform, a picture for a screen).

    from sandbox_kit.iot_files import Files

    files = Files(device)                          # with the token the device has: no API key
    files = Files(app)                             # or with the key of an App
    files.put("pump1/latest.csv", data)             # the same name again makes a new version
    data = files.get("signage/menu.png")

Every call returns when it is answered; meanwhile the device or the app does nothing else. It is a file of
its own so that a board that sends no files does not load it.
"""

import json

from . import platform
from .http import BUSY, DONE, Error
from .iot import IDLE, WAITING, _sleep_ms

_TRIES = 3
_QUIET_MS = 15000
_READY_MS = 60000
_PIECE = 1024 if platform.MICRO else 16384
_ROOM = 16000
_TYPES = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "gif": "image/gif", "webp": "image/webp", "json": "application/json",
          "txt": "text/plain", "csv": "text/csv", "html": "text/html", "pdf": "application/pdf", "wav": "audio/wav", "mp3": "audio/mpeg"}


def _name(name):
    if not isinstance(name, str) or not name:
        raise ValueError("a file name is needed")
    for c in name:
        if not ("a" <= c <= "z" or "A" <= c <= "Z" or "0" <= c <= "9" or c in "._-/"):
            raise ValueError('a file name is letters, digits, ".", "_" and "-" in parts joined by "/"')
    return "/files/" + name


def _ascii(text):
    """A header takes ASCII; JSON can say the rest with \\u (MicroPython does not by itself)."""
    out = []
    for c in text:
        n = ord(c)
        out.append(c if n < 128 else "\\u%04x" % n if n < 65536 else "\\u%04x\\u%04x" % (0xD7C0 + (n >> 10), 0xDC00 + (n & 1023)))
    return "".join(out)


def _wait_for_room(sleep):
    """What is on its way out takes the memory of an ESP32; without any left the Wi-Fi stands still for minutes."""
    try:
        from esp32 import HEAP_DATA, idf_heap_info
    except ImportError:
        return
    for _ in range(1000):
        if max(i[2] for i in idf_heap_info(HEAP_DATA)) > _ROOM:
            return
        sleep(10)
    raise OSError("no memory to send with")


class Files:
    def __init__(self, owner):
        """owner: a Device (start it first) or an App."""
        self._owner = owner
        self._device = hasattr(owner, "hardware_id")
        self._sleep = _sleep_ms if self._device else owner._sleep

    def put(self, name, data, type=None, meta=None):
        """Puts a file: bytes, a str as UTF-8, or a file opened with "rb", which is read in pieces (for a board
        that has no room for all of it). type: its media type (known from the end of the name for
        the usual ones). meta: a dict of short strings kept with it. Returns what info() does."""
        if isinstance(data, str):
            data = data.encode()
        path = _name(name)
        end = name.split(".")[-1].lower() if "." in name else ""
        headers = "Content-Type: %s\r\n" % (type or _TYPES.get(end) or "application/octet-stream")
        if meta:
            headers += "X-File-Meta: %s\r\n" % _ascii(json.dumps(meta))
        key = "".join("%08x" % self._owner._random() for _ in range(4))
        return self._ask("PUT", ("/device" if self._device else "") + path, data, key, headers)["file"]

    def get(self, name, version=None, write=None):
        """The contents (bytes). version: an earlier one. write: f(data) gets the contents in pieces instead,
        for a board that has no room for all of it (then a lost connection is not tried again)."""
        pieces = []
        self._ask("GET", _name(name) + ("" if version is None else "?version=%d" % version), write=write or pieces.append, pieces=None if write else pieces)
        return None if write else b"".join(pieces)

    def info(self, name):
        """What is known about a file, a dict: "name", "version", "type", "size", "sha256", "meta", "updated"."""
        return self._ask("GET", _name(name) + "?info=1")["file"]

    def list(self, prefix=None, limit=None, cursor=None):
        """A page of files in the order of their names: (files, cursor of the next page or None)."""
        q = []
        if prefix:
            q.append("prefix=" + _name(prefix)[7:])
        if limit is not None:
            q.append("limit=%d" % limit)
        if cursor:
            q.append("cursor=" + "".join("%%%02X" % b for b in cursor.encode()))
        j = self._ask("GET", "/files" + ("?" + "&".join(q) if q else ""))
        return j["files"], j.get("next_cursor")

    def delete(self, name):
        """Deletes a file and its earlier versions."""
        self._ask("DELETE", _name(name))

    # ---- Requests -------------------------------------------------------------------------------------

    def _ask(self, method, path, body=None, key=None, headers="", write=None, pieces=None):
        """Up to three times when no answer came or the server failed; with the same key it is done once."""
        i, again = 1, self._device
        while True:
            token = self._ready()
            self._given = 0
            try:
                return self._once(method, path, body, token, key, headers, write)
            except Error as e:
                if e.status == 401 and again:
                    again = False  # the temporary token ended: once more with a new one
                    self._owner._temporary = None
                    continue
                if i >= _TRIES or 0 < e.status < 500 or (e.retry_after or 0) > 5 or (self._given and pieces is None):
                    raise
                if pieces:
                    pieces[:] = []
                self._sleep((e.retry_after or i) * 1000)
                i += 1

    def _once(self, method, path, body, token, key, headers, write):
        http, now = self._owner._http, self._owner._now

        def sink(data):
            self._given += len(data)
            write(data)
            return True

        if body is None:
            started = http.request(method, path, None, token, key, sink if write else None)
        else:
            started = self._upload(http, path, body, token, key, headers)
        state = BUSY if started else None
        since, given = now(), 0
        while state == BUSY:
            state = http.poll()
            if self._given != given:
                since, given = now(), self._given
            elif state == BUSY:
                if now() - since > _QUIET_MS:
                    http.cut()
                    raise Error(0, "timeout", "no answer in time")
                self._sleep(2)
        if state != DONE:
            raise Error(0, "network", http.error)
        if http.status == 200 and write:
            return None
        try:
            j = json.loads(http.answer)
        except ValueError:
            j = None
        good = 200 <= http.status < 300
        if good and isinstance(j, dict):
            return j
        j = j if isinstance(j, dict) else {}
        raise Error(0 if good else http.status, j.get("error", "not_json"), j.get("message", "HTTP %d" % http.status), http.retry_after)

    def _upload(self, http, path, body, token, key, headers):
        """PUT, without a copy of the whole body. It holds up the program until everything is on its way."""
        opened = hasattr(body, "read")
        size = body.seek(0, 2) if opened else len(body)
        head = "PUT %s%s HTTP/1.1\r\nHost: %s%s\r\nUser-Agent: sandbox-kit-python\r\n%sContent-Length: %d\r\nIdempotency-Key: %s\r\n" % (
            http.base, path, http.host, "" if http.port in (80, 443) else ":%d" % http.port, headers, size, key)
        if token:
            head += "Authorization: Bearer %s\r\n" % token

        def send():  # again from the start, when the server had closed the connection
            http._send((head + "\r\n").encode())
            if opened:
                body.seek(0)
            for i in range(0, size, _PIECE):  # the timeout is for each piece
                _wait_for_room(self._sleep)
                http._send(body.read(_PIECE) if opened else memoryview(body)[i:i + _PIECE])

        http._sink = None
        http._request = send
        return http._transmit(http._sock is not None and http.clock() < http._keep_until)

    def _ready(self):
        """Has the connection free, and returns the token to ask with."""
        o = self._owner
        if not self._device:
            o._free()
            return o.key
        end = o._now() + _READY_MS
        while True:
            if not o.running:
                raise Error(0, "stopped", "start the device first")
            if o.phase == WAITING:
                o._http.cut()  # it carries no uploads, so nothing is in doubt
                o.phase = IDLE
                o._next_at = o._now()
            loading = o._addon and o._addon._state == "loading"
            if o.phase == IDLE and not loading and o._temporary and o._now() < o._temporary_ends:
                return o._temporary
            if o._now() > end:
                raise Error(0, "network", "the device is not connected")
            if o.phase == IDLE and not loading:
                o._next_at = o._now()  # a hello now, not when the next sync is due
            # Or an answer on its way. The wait after a failure is kept to.
            o.loop()
            if o.phase != IDLE or not o._temporary:
                self._sleep(2)
