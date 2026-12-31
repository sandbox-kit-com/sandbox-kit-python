"""IoT Sandbox Kit: a device that sends records and takes instructions.

    from sandbox_kit.iot import Device

    device = Device("https://iot.sandbox-kit.com/v1/w/<ID>", hardware_id="my-first-lamp")

    @device.on_desired
    def desired(state):
        device.report({"led": state.get("led")})

    device.start()
    while True:
        device.loop()          # call it often; it returns at once, also while it waits
        ...

It says hello, then syncs again and again: everything you queued goes up, everything waiting for the
device comes down, and the server says when to come back.
"""

import json

from . import platform
from .http import BUSY, DONE, Error, Http

STOPPED, IDLE, HELLO, SYNC, WAITING = "stopped", "idle", "hello", "sync", "waiting"

_WAIT_S = 25
_TIMEOUT_MS = 15000
_SLOW_MS = 300000
_LINES = 50


def workspace_of(url):
    before, sep, rest = url.partition("/v1/w/")
    rest = rest.strip("/")
    if not sep or not before.startswith("http") or not rest or "/" in rest or "<" in rest:
        raise ValueError("url is the API URL of a workspace: https://iot.sandbox-kit.com/v1/w/<ID>")
    return rest


def _epoch(iso):
    """ "2026-12-18T09:10:00.000Z" as epoch milliseconds; 0 when it is not one."""
    try:
        y, mo, d = int(iso[0:4]), int(iso[5:7]), int(iso[8:10])
        seconds = int(iso[11:13]) * 3600 + int(iso[14:16]) * 60 + int(iso[17:19])
    except (TypeError, ValueError):
        return 0
    y -= mo <= 2
    era, yoe = y // 400, y % 400
    doy = (153 * (mo + (-3 if mo > 2 else 9)) + 2) // 5 + d - 1
    return ((era * 146097 + yoe * 365 + yoe // 4 - yoe // 100 + doy - 719468) * 86400 + seconds) * 1000


class Thing:
    """What a device has in common with one behind a gateway: what goes up, and what comes down."""

    def __init__(self, now, max_records):
        self._now = now
        self.max_records = max_records
        self.desired = None
        self.config = None
        self.reported = {}
        self._have = {}
        self._records = []
        self._up = {}
        self._told = {}
        self._commands = {}

    # ---- Being told. Use them as decorators, or call them with a function. --------------------------

    def _on(self, what, f):
        self._told.setdefault(what, []).append(f)
        return f

    def on_desired(self, f):
        """f(state): the state asked for changed (or this is the first one)."""
        return self._on("desired", f)

    def on_config(self, f):
        return self._on("config", f)

    def on_dropped(self, f):
        """f(count, reason): uploads that will never be sent."""
        return self._on("dropped", f)

    def on_command(self, name, f=None):
        """@device.on_command("beep"): f(args) handles the commands of one name. What it returns is the
        result; when it raises, the command failed. @device.on_command(None): f(command) gets the
        others; return their results with result()."""
        if f is None:
            return lambda g: self.on_command(name, g)
        self._commands[name] = f
        return f

    def _tell(self, what, *args):
        for f in self._told.get(what, ()):
            f(*args)

    # ---- Sending up ---------------------------------------------------------------------------------

    def send(self, channel, record):
        """Sends a record (a dict) to a channel. Returns at once. Give "time" when it was measured earlier."""
        self._records.append((channel, self._now(), record))
        if len(self._records) > self.max_records:
            self._records.pop(0)
            self._tell("dropped", 1, "too_many")

    def report(self, state):
        """Reports the current state. It is merged; None removes a key."""
        for k, v in state.items():
            if v is None:
                self.reported.pop(k, None)
            else:
                self.reported[k] = v
        self._up.setdefault("reported", {}).update(state)

    def event(self, type, data=None, level="info"):
        self._line("events", {"type": type, "level": level, "data": data or {}})

    def log(self, message, level="info"):
        self._line("logs", {"level": level, "message": message})

    def result(self, id, done=True, result=None):
        """The result of a command that has no handler of its own."""
        self._line("results", {"id": id, "status": "done" if done else "failed", "result": result or {}})

    def _line(self, kind, line):
        self._up.setdefault(kind, []).append(line)

    def _queued(self):
        return bool(self._records) or bool(self._up)

    def _fill(self, body, most, offset):
        """Moves what is queued into the body of a request. Returns how many lines that are."""
        up = self._up
        records, self._records = self._records[:most], self._records[most:]
        count = len(records)
        if records:
            channels = body["records"] = {}
            for channel, at, record in records:
                if "time" not in record and offset is not None:
                    record = dict(record)
                    record["time"] = at + offset
                channels.setdefault(channel, []).append(record)
        for k in ("reported", "info", "active"):
            if k in up:
                body[k] = up.pop(k)
        for k in ("logs", "events", "results"):
            if k in up:
                body[k] = up[k][:_LINES]
                count += len(body[k])
                up[k] = up[k][_LINES:]
                if not up[k]:
                    del up[k]
        return count

    # ---- What came down -----------------------------------------------------------------------------

    def _down(self, j):
        desired, config = j.get("desired"), j.get("config")
        if desired:
            self.desired, self._have["desired"] = desired["value"], desired["version"]
            self._tell("desired", self.desired)
        if config:
            self.config, self._have["config"] = config["value"], config["version"]
            self._tell("config", self.config)
        had = self._have.get("commands", -1)
        if j.get("last_command", -1) > had:
            self._have["commands"] = j["last_command"]
        for c in j.get("commands") or []:
            # Handed over again after a lost answer: each command runs once.
            if int(c["id"]) > had:
                self._command(c)

    def _command(self, c):
        f = self._commands.get(c["name"])
        if f is None:
            if None in self._commands:
                self._commands[None](c)
            return
        done = True
        try:
            result = f(c.get("args") or {})
        except Exception as e:
            done, result = False, {"message": str(e)}
        if c.get("needs_result", True):
            self.result(c["id"], done, result if isinstance(result, dict) or result is None else {"value": result})


class Device(Thing):
    def __init__(self, url, hardware_id=None, hardware=None, firmware_version=None, info=None, device_token=None,
                 provisioning_token=None, store=None, wait=True, batch_ms=1000, max_records=None, ca=None, verify=True,
                 http=None, clock=None, random32=None, key=None):
        """url: the API URL of the workspace. hardware_id: tells this device apart, the same after a
        restart (known on boards). store: keeps the device token across restarts: an object with
        load(workspace) and save(workspace, token), or the name of a file; boards have a place already.
        ca, verify: for https:// (the server's CA certificate; on a PC the system's are used).
        key: signs hello instead of showing a token (iot_key.Key)."""
        self._workspace = workspace_of(url)
        self._http = http or Http(url, ca=ca, verify=verify, max_answer=32768 if platform.MICRO else None)
        self.hardware_id = hardware_id or platform.board_id()
        if not self.hardware_id:
            raise ValueError("hardware_id is needed: a value that tells this device apart")
        self.hardware = hardware or platform.board_model()
        self.firmware_version = firmware_version
        self._info = info
        self._provisioning = provisioning_token
        self._signer = key
        self._store = platform.FileStore(store) if isinstance(store, str) else store or platform.board_store()
        self.wait = wait
        self.batch_ms = batch_ms
        Thing.__init__(self, clock or platform.Clock(), max_records or (200 if platform.MICRO else 1000))
        self._random = random32 or platform.random32

        self.name = None  #: Given by the server.
        self.authentication = None  #: "none", "token" or "key".
        self.phase = STOPPED
        self.running = False
        self._token = (self._store.load(self._workspace) if self._store else None) or device_token
        self._temporary = None
        self._temporary_ends = 0
        self._offset = None  # server time minus our clock
        self._batch = None  # sent, not answered yet: goes again with the same key until it is
        self._batch_key = self._hello_key = None
        self._batch_count = 0
        self._key_base = "".join("%08x" % self._random() for _ in range(4))
        self._keys = 0
        self._next_at = self._not_before = self._started_at = 0
        self._last_upload = -(1 << 60)
        self._failures = self._refusals = 0
        self._gateway = None  # what it carries for others goes with every sync (iot_gateway.Gateway)
        self._addon = None  # works between the syncs, over the same connection (iot_ota.Ota)

    # ---- Being told. Use them as decorators, or call them with a function. --------------------------

    def on_firmware(self, f):
        return self._on("firmware", f)

    def on_hello(self, f):
        """f(name)"""
        return self._on("hello", f)

    def on_device_token(self, f):
        return self._on("device_token", f)

    def on_error(self, f):
        """f(error). The device goes on by itself, unless the workspace is gone."""
        return self._on("error", f)

    # ---- Sending up ---------------------------------------------------------------------------------

    def info(self, values):
        """What the device is, when it changed ("rssi", "free_heap"...)."""
        self._up.setdefault("info", {}).update(values)

    def firmware_status(self, status, version, message=None):
        """status: "downloading", "installing", "done" or "failed"."""
        self._line("firmware_status", {"status": status, "version": version, "message": message or ""})
        if status == "done":
            self.firmware_version = version

    def active(self):
        """Asks the server to answer at once for a while (just after a button press, for example)."""
        self._up["active"] = True

    # ---- Running ------------------------------------------------------------------------------------

    def start(self):
        if not self.running:
            self.running = True
            self.phase = IDLE
            self._next_at = self._not_before = self._now()

    def stop(self):
        """Stops, and cuts short a request on its way. What was queued stays queued."""
        if self.phase in (HELLO, SYNC, WAITING):
            self._http.cut()
        if self._addon and self.running:
            self._addon.stop()
        self.running = False
        self.phase = STOPPED

    def loop(self):
        if not self.running:
            return
        if self.phase in (HELLO, SYNC, WAITING):
            state = self._http.poll()
            now = self._now()
            if state == DONE:
                self._answered()
                platform.tidy()  # the next connection needs the memory in one piece
            elif state != BUSY:
                self._failed(0, "network", self._http.error)
            elif self.phase == WAITING and self._has_uploads() and self._upload_at() <= now:
                # Something to say: end the wait. It carries no uploads, so nothing is in doubt.
                self._http.cut()
                self.phase = IDLE
                self._next_at = now
            elif now - self._started_at > _TIMEOUT_MS + (_WAIT_S * 1000 if self.phase == WAITING else 0):
                self._http.cut()
                self._failed(0, "timeout", "no answer in time")
        # The addon goes first, also right after an answer: a wait begun now would hold it up.
        if self.running and self.phase == IDLE and not (self._addon and self._addon.loop()):
            self._turn()

    def flush(self, timeout_ms=30000):
        """Runs until everything queued has gone up (for a device that sleeps next). False when it did not."""
        end = self._now() + timeout_ms
        while self.running and (self._has_uploads() or not self._temporary) and self._now() < end:
            self.loop()
            _sleep_ms(5)
        return not self._has_uploads()

    def run_forever(self, each=None):
        """start() and loop() for a program that does nothing else. each: called on every round."""
        self.start()
        while self.running:
            self.loop()
            if each:
                each()
            _sleep_ms(10)

    def epoch_ms(self):
        """The server's time now (epoch milliseconds); None before the first answer."""
        return None if self._offset is None else self._now() + self._offset

    @property
    def device_token(self):
        return self._token

    def set_device_token(self, token):
        """Writes another device token in (None: it was lost), and says hello again."""
        self._token = token
        self._save(token)
        self._temporary = self._hello_key = None
        if self.phase == WAITING:
            self._http.cut()
            self.phase = IDLE
        self._next_at = self._not_before = self._now()

    def _save(self, token):
        try:
            if self._store:
                self._store.save(self._workspace, token)
                return True
            if token:
                self._tell("error", Error(0, "store", "no place to keep the device token: it is lost at the next restart (give store=)"))
            return True
        except Exception as e:
            self._tell("error", Error(0, "store", "the device token could not be saved: %s" % (e,)))
            return False

    def _has_uploads(self):
        return self._batch is not None or self._queued() or bool(self._gateway and self._gateway._queued())

    def _upload_at(self):
        return max(self._not_before, self._last_upload + self.batch_ms)

    def _turn(self):
        now = self._now()
        uploads = self._has_uploads()
        at = min(self._next_at, self._upload_at()) if uploads else self._next_at
        if now < at or now < self._not_before:
            return
        # A hello shortly before the temporary token ends saves a refused request.
        if not self._temporary or now >= self._temporary_ends:
            self._say_hello()
        else:
            # A new program on trial needs the answer at once: no waiting for instructions.
            self._sync(self.wait and not uploads and not (self._addon and self._addon.on_trial))

    def _key(self):
        self._keys += 1
        return "%s-%d" % (self._key_base, self._keys)

    def _post(self, phase, path, body, token, key, signer=None):
        if self._have:
            body["have"] = self._have
        self.phase = phase
        self._started_at = self._now()
        text, signature = json.dumps(body), ()
        if signer:
            try:
                headers = signer._headers(self, path, text)
            except (OSError, ValueError) as e:
                self._failed(0, "key", str(e))
                return
            if not headers:
                self._failed(0, "network", self._http.error or "the server did not tell the time")
                return
            signature = (headers,)
        if not self._http.post(path, text, token, key, *signature):
            self._failed(0, "network", self._http.error)

    def _say_hello(self):
        body = {"hardware_id": self.hardware_id}
        body.update(self._info or {})
        if self.hardware:
            body["hardware"] = self.hardware
        if self.firmware_version:
            body["firmware_version"] = self.firmware_version
        if not self._token and self._provisioning:
            body["provisioning_token"] = self._provisioning
        self._temporary = None
        if self._signer and not self._signer._introduce(body):
            # Each try has a signature of its own (one is taken once), so it needs no key against doubles.
            body.pop("provisioning_token", None)
            self._post(HELLO, "/hello", body, None, None, self._signer)
            return
        # Sent again with the same key, a hello whose answer was lost gives the same answer.
        self._hello_key = self._hello_key or self._key()
        self._post(HELLO, "/hello", body, self._token, self._hello_key)

    def _sync(self, wait):
        if self._batch is None and self._has_uploads():
            self._take_batch()
        body = dict(self._batch or {})
        # Uploads never wait: a wait that is cut then has nothing that could have been taken or not.
        wait = wait and self._batch is None
        if wait:
            body["can_wait"] = _WAIT_S
        if self._gateway and self._batch is None:
            self._gateway._fill(body, 0)
        self._post(WAITING if wait else SYNC, "/sync", body, self._temporary, None if self._batch is None else self._batch_key)

    def _take_batch(self):
        batch, up = {}, self._up
        most = 50 if platform.MICRO else 500
        self._batch_count = self._fill(batch, most, self._offset)
        if self._gateway:
            self._batch_count += self._gateway._fill(batch, most - self._batch_count)
        if "firmware_status" in up:
            batch["firmware_status"] = up["firmware_status"].pop(0)
            if not up["firmware_status"]:
                del up["firmware_status"]
        self._batch, self._batch_key = batch, self._key()

    # ---- Answers ------------------------------------------------------------------------------------

    def _answered(self):
        status = self._http.status
        try:
            j = json.loads(self._http.answer)
        except ValueError:
            j = None
        good = 200 <= status < 300
        if not good or not isinstance(j, dict):
            j = j if isinstance(j, dict) else {}
            # A success that is not JSON did not come from the API (a captive portal, a proxy).
            self._failed(0 if good else status, j.get("error", "not_json"), j.get("message", "HTTP %d" % status), self._http.retry_after)
            return
        phase, self.phase = self.phase, IDLE
        self._failures = 0
        if phase == HELLO:
            self._hello_answered(j)
            if self._signer:
                self._signer._ready(self)
            if self._addon:
                self._addon.answered(False)
            return
        self._refusals = 0
        if self._batch is not None:
            self._last_upload = self._now()
            self._batch = None
        self._take(j, phase == WAITING)
        if self._addon:
            self._addon.answered(True)

    def _hello_answered(self, j):
        now = self._now()
        self._hello_key = None
        self._temporary = j["temporary_token"]
        self.name = j["device"]
        self.authentication = j["authentication"]
        epoch = j.get("epoch_ms", 0)
        if epoch:
            self._offset = epoch - (self._started_at + now) // 2
        ends = _epoch(j.get("expires")) - epoch
        self._temporary_ends = now + (max(ends - 15000, ends // 2) if epoch and ends > 0 else 1 << 60)
        token, again = j.get("device_token"), False
        # Saved first, used after: saying hello with it tells the server it was kept.
        if token and self._save(token):
            self._token = token
            self._temporary = None
            again = True
            self._tell("device_token", token)
        if self._signer and self._signer._taken() and self._provisioning:
            # The first hello signed with the key tells the server the device has it.
            self._temporary = None
            again = True
        self._tell("hello", self.name)
        self._take(j, False)
        if again:
            self._next_at = now

    def _take(self, j, waited):
        """What came down, and when to come back."""
        now = self._now()
        load, seconds = j.get("load"), j.get("next_sync")
        active = "active_until" in j or j.get("always_active")
        # Active: wait for the next instruction at once. "load" says the server takes no waits now.
        if active and not waited and self.wait and not load:
            delay = 0
        else:
            delay = self._jitter((60 if seconds is None else seconds) * 1000)
        if waited and delay == 0 and not (j.get("desired") or j.get("config") or j.get("commands")):
            delay = 250
        self._next_at = now + delay
        # A busy server stretches the interval; uploads keep to it too, and go up together then.
        if load in ("busy", "overloaded"):
            self._not_before = self._next_at

        self._down(j)
        if self._gateway:
            self._gateway._answered(j.get("children") or {})
        firmware = j.get("firmware")
        if firmware:
            self._tell("firmware", firmware.get("firmware") or firmware)

    def _failed(self, status, code, message, retry_after=None):
        """What to do after a failure. Nothing queued is lost, except what the server refuses for good."""
        now = self._now()
        phase, self.phase = self.phase, IDLE
        if self._signer and code == "bad_signature" and self._signer._refused(self, message):
            self._next_at = self._not_before = now
            return
        if status == 401 and phase != HELLO:
            # The temporary token ended: hello, then the same batch again. When that keeps happening,
            # another device is saying hello with this hardware ID; do not fight at full speed.
            self._temporary = None
            self._next_at = now
            self._refusals += 1
            self._not_before = now + self._backoff() if self._refusals > 2 else now
        elif status == 401 and code == "unknown_token" and self._token and self._provisioning:
            self._token = self._hello_key = None
            self._not_before = self._next_at = now
        elif status in (401, 403):
            # Someone has to change something on the screen first.
            self._temporary = self._hello_key = None
            self._not_before = now + _SLOW_MS
        elif status == 404:
            self.running = False
            self.phase = STOPPED
        elif status == 0 or status == 429 or status >= 500:
            wait = self._backoff()
            self._not_before = now + (self._jitter(retry_after * 1000) if retry_after else wait)
        else:
            # Refused for what it says: the same again would be refused again.
            self._hello_key = None
            self._not_before = now + self._backoff()
            if self._batch is not None:
                self._batch = None
                self._tell("dropped", self._batch_count, code)
        self._tell("error", Error(status, code, message))

    def _backoff(self):
        """1 s, 2 s, 4 s ... up to 5 minutes, spread so that many devices do not come back together."""
        ms = min(_SLOW_MS, 1000 << min(self._failures, 9))
        self._failures += 1
        return self._jitter(ms)

    def _jitter(self, ms):
        return ms + ms * (self._random() % 1000) // 5000


def _sleep_ms(ms):
    import time
    if hasattr(time, "sleep_ms"):
        time.sleep_ms(ms)
    else:
        time.sleep(ms / 1000)
