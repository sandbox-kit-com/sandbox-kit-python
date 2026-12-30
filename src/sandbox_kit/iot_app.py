"""IoT Sandbox Kit: a program of yours that works with devices. It reads what channels and devices have,
gives instructions, and is told when something changes.

    from sandbox_kit.iot_app import App

    app = App("https://iot.sandbox-kit.com/v1/w/<ID>", key="<API key>")
    print(app.latest("room"))                      # reading and operating: returns when it is answered
    app.set_desired("my-lamp", {"led": "on"})
    print(app.command("my-lamp", "beep").finished().result)

    @app.on_record("room")                         # now, and each time one arrives
    def room(record):
        print(record["values"])

    app.run_forever()                              # or call app.loop() often in a loop of yours

Everything followed shares one wait (the server has few places for waits). A lost connection is made
again without missing a change, and what is sent again after a lost answer is not done twice.
It is a file of its own so that a board that is only a device does not load it.
"""

import json

from . import platform
from .http import BUSY, DONE, Error, Http
from .iot import _sleep_ms, workspace_of

_WAIT_S = 25
_MOST = 20
_TRIES = 3
_ENDED = ("done", "failed", "expired")
_KINDS = {"channel": "channels", "device": "devices", "var": "vars", "command": "commands"}
_PLAIN = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.~"


def _quote(text):
    return "".join(chr(b) if chr(b) in _PLAIN else "%%%02X" % b for b in text.encode())


def _part(name):
    if not isinstance(name, str) or not name:
        raise ValueError("a name is needed")
    return _quote(name)


def _query(path, values):
    """values: (name, value) pairs; those with None are left out. A datetime goes as ISO 8601."""
    q = "&".join("%s=%s" % (k, _quote(v.isoformat() if hasattr(v, "isoformat") else str(v))) for k, v in values if v is not None)
    return path + "?" + q if q else path


class _Target:
    def __init__(self, kind, name, path):
        self.kind = kind
        self.name = name
        self.path = path
        self.listeners = []  # (function, function for errors or None)
        self.known = False
        self.value = None


class App:
    def __init__(self, url, key=None, ca=None, verify=True, timeout_ms=15000, one_connection=None, http=None, clock=None, sleep_ms=None, random32=None):
        """url: the API URL of the workspace. key: an API key of the workspace. Reading channels usually
        works without one; device states, commands and variables need one. ca, verify: as for Device.
        one_connection: end the wait for each request of yours, and wait again after it, instead of using a
        second connection (so on boards, where two do not fit in the memory with https://)."""
        workspace_of(url)
        http = http or (lambda: Http(url, ca=ca, verify=verify, max_answer=32768 if platform.MICRO else None))
        self.key = key
        self.timeout_ms = timeout_ms
        self._http = http()  # for what returns when it is answered
        # For the wait, and reading what changed.
        self._watch = self._http if (platform.MICRO if one_connection is None else one_connection) else http()
        self._now = clock or platform.Clock()
        self._sleep = sleep_ms or _sleep_ms
        self._random = random32 or platform.random32
        self._targets = {}
        self._errors = []
        self._calls = []  # what is to be told, once the network part of loop() is done
        self._cursor = None
        self._doing = None  # "watch", or the target being read
        self._first = False
        self._reads = []
        self._probe = None  # after a refusal: what is still to be tried one by one
        self._refusal = None
        self._dropped = False
        self._started_at = self._next_at = 0
        self._failures = 0
        self._closed = False

    # ---- Reading ------------------------------------------------------------------------------------

    def latest(self, channel, device=None):
        """The record measured last, or None."""
        return self._get(_query("/channels/%s/latest" % _part(channel), (("device", device),)))["record"]

    def records(self, channel, start=None, end=None, device=None, limit=None, cursor=None):
        """A page of records, newest first: (records, cursor of the next page or None)."""
        j = self._get(_query("/channels/%s/records" % _part(channel),
                             (("from", start), ("to", end), ("device", device), ("limit", limit), ("cursor", cursor))))
        return j["records"], j.get("next_cursor")

    def all_records(self, channel, start=None, end=None, device=None):
        """Every record of a range, newest first: for r in app.all_records("room")."""
        cursor = None
        while True:
            page, cursor = self.records(channel, start, end, device, 20 if platform.MICRO else 100, cursor)
            for r in page:
                yield r
            if not cursor:
                return

    def rollups(self, channel, period=None, field=None, start=None, end=None, limit=None):
        """Count, average, minimum and maximum per "hour" or "day": for long charts."""
        return self._get(_query("/channels/%s/rollups" % _part(channel),
                                (("period", period), ("field", field), ("from", start), ("to", end), ("limit", limit))))["rollups"]

    def state(self, device):
        """The state of a device: "desired" (asked for), "reported" (what it says it is), and more."""
        return self._get("/devices/%s/state" % _part(device))

    def variable(self, name):
        """The value of a shared variable; None when it was never written."""
        return self._get("/vars/" + _part(name))["value"]

    # ---- Sending and operating ----------------------------------------------------------------------

    def send(self, channel, record):
        """Sends a record (a dict) to a channel."""
        self._post("/channels/" + _part(channel), record)

    def set_desired(self, device, state):
        """Asks a device to be in a state. It is merged; None removes a key. The device reports when it is."""
        self._post("/devices/%s/state/set" % _part(device), {"desired": state})

    def set_variable(self, name, value):
        self._post("/vars/%s/set" % _part(name), {"value": value})

    def command(self, device, name, args=None, expires_s=None, needs_result=None):
        """Has a device do something once. command.finished() waits for its result. expires_s: how long it
        may wait for the device. needs_result=False: a message, for which the device returns nothing."""
        return self._commands("/devices/" + _part(device), name, args, expires_s, needs_result)[0]

    def command_all(self, name, args=None, tag=None, profile=None, expires_s=None, needs_result=None):
        """The same to every device with a tag, or of a profile. Returns a list of commands."""
        if (tag is None) == (profile is None):
            raise ValueError("give tag= or profile=")
        return self._commands("/tags/" + _part(tag) if tag is not None else "/profiles/" + _part(profile), name, args, expires_s, needs_result)

    def get_command(self, device, id):
        """A command sent before."""
        return Command(self, self._get("/devices/%s/commands/%s" % (_part(device), _part(id)))["command"])

    def _commands(self, path, name, args, expires_s, needs_result):
        body = {"name": name, "args": args or {}}
        if expires_s is not None:
            body["expires_s"] = expires_s
        if needs_result is not None:
            body["needs_result"] = needs_result
        return [Command(self, c) for c in self._post(path + "/commands", body)["commands"]]

    # ---- Following. Use them as decorators, or call them with a function. -----------------------------

    def on_record(self, channel, f=None, error=None):
        """f(record): the newest record of a channel, now and each time one arrives (None: none yet). When
        several arrive at once only the newest is told; records() has them all. error: f(Error) when
        this channel cannot be followed; without it on_error is told."""
        return self._follow("channels", channel, "/channels/%s/latest" % _part(channel), f, error)

    def on_state(self, device, f=None, error=None):
        """f(state): the state of a device, now and each time the device reports."""
        return self._follow("devices", device, "/devices/%s/state" % _part(device), f, error)

    def on_variable(self, name, f=None, error=None):
        """f(value): a shared variable, now and each time it is written."""
        return self._follow("vars", name, "/vars/" + _part(name), f, error)

    def wait_state(self, device, want, timeout_ms=70000):
        """Waits until the device reports this, and returns what it reports. want: a dict that must be in it,
        or f(reported). Raises Error when it does not in time; the message says what it reported last. A
        device that is not active hears of a new desired state at its next sync, up to a minute later."""
        return self._wait_for("devices", device, "/devices/%s/state" % _part(device), lambda s: s["reported"], want, timeout_ms)

    def wait_record(self, channel, want, after=None, timeout_ms=70000):
        """Waits for a record, and returns it. want: a dict that must be in its values, or f(values). Records
        already there count too, unless after= is one of them (such as latest() from before): then only
        those the server received later."""
        def newest(_):
            for r in self.records(channel, limit=20)[0]:
                if after and r["received"] <= after["received"]:
                    break
                if _fits(want, r["values"]):
                    found.append(r)
                    return r["values"]
            return None
        found = []
        self._wait_for("channels", channel, "/channels/%s/latest" % _part(channel), newest, lambda values: values is not None, timeout_ms)
        return found[-1]

    def _wait_for(self, kind, name, path, read, want, timeout_ms):
        seen, problems, end = [], [], self._now() + timeout_ms
        f = lambda value: seen.append(value)  # one of its own, to forget only this one
        self._follow(kind, name, path, f, problems.append)
        last = None
        try:
            while True:
                self.loop()
                if problems:
                    raise problems[0]
                if seen:
                    last = read(seen.pop())
                    seen.clear()
                    if _fits(want, last):
                        return last
                if self._now() >= end:
                    raise Error(0, "timeout", "%s: not %s in %d s; it is %s" % (name, want if isinstance(want, dict) else "as wanted", timeout_ms // 1000, last))
                self._sleep(5)
        finally:
            self.forget(f)

    def on_error(self, f):
        """f(error): errors while following, when they last longer than one try. The app goes on by itself."""
        self._errors.append(f)
        return f

    def forget(self, f):
        """Stops telling this function."""
        for id, t in list(self._targets.items()):
            left = [x for x in t.listeners if x[0] is not f]
            if len(left) == len(t.listeners):
                continue
            t.listeners = left
            if not left:
                del self._targets[id]
                self._cut_wait()  # the one on its way names it

    def close(self):
        """Stops following everything."""
        self._closed = True
        targets, self._targets = self._targets, {}
        self._stop_asking()
        self._http.cut()
        for t in targets.values():
            for _, error in t.listeners:
                if t.kind == "commands" and error:
                    error(Error(0, "closed", "the app was closed"))

    def _follow(self, kind, name, path, f, error):
        if f is None:
            return lambda g: self._follow(kind, name, path, g, error)
        if self._closed:
            raise Error(0, "closed", "the app was closed")
        id = kind + ":" + name
        t = self._targets.get(id)
        if t is None:
            if len(self._targets) >= _MOST:
                raise ValueError("one app follows up to %d things" % _MOST)
            t = self._targets[id] = _Target(kind, name, path)
            self._cursor = None
            self._cut_wait()
        elif t.known:
            self._calls.append((t, f, t.value))
        t.listeners.append((f, error))
        return f

    # ---- Running --------------------------------------------------------------------------------------

    def loop(self):
        """Goes on with what has arrived, and tells it. Returns at once."""
        if self._targets:
            self._go_on()
        elif self._doing or self._reads or self._cursor:
            self._stop_asking()
        while self._calls:
            t, f, value = self._calls.pop(0)
            if t is None or any(x[0] is f for x in t.listeners):
                f(value)

    def run_forever(self, each=None):
        """loop() for a program that does nothing else, until close(). each: called on every round."""
        while not self._closed:
            self.loop()
            if each:
                each()
            self._sleep(10)

    def _go_on(self):
        now = self._now()
        if self._doing:
            state = self._watch.poll()
            if state == DONE:
                self._answered()
                platform.tidy()  # the next connection needs the memory in one piece
            elif state != BUSY:
                self._failed(Error(0, "network", self._watch.error))
            elif now - self._started_at > self.timeout_ms + (_WAIT_S * 1000 if self._doing == "watch" else 0):
                self._watch.cut()
                self._failed(Error(0, "timeout", "no answer in time"))
        if self._doing:
            return
        reads = self._reads if self._probe is None else self._probe
        while reads:
            t = reads.pop(0)
            if self._targets.get(t.kind + ":" + t.name) is t:
                self._ask(t, t.path)
                return
        if self._probe is not None:
            self._probed()
        if now >= self._next_at:
            self._first = self._cursor is None
            # Without a cursor the server answers at once with the one of now; then everything is read.
            # Changes between that and the next request are after the cursor, so none is missed.
            values = [] if self._first else [("cursor", self._cursor), ("wait", _WAIT_S)]
            for kind in ("channels", "devices", "vars", "commands"):
                names = [t.name for t in self._targets.values() if t.kind == kind]
                if names:
                    values.append((kind, ",".join(names)))
            self._ask("watch", _query("/watch", values))

    def _ask(self, what, path):
        self._doing = what
        self._started_at = self._now()
        if not self._watch.request("GET", path, None, self.key):
            self._failed(Error(0, "network", self._watch.error))

    def _answered(self):
        what = self._doing
        try:
            j = _answer(self._watch)
        except Error as e:
            self._failed(e)
            return
        self._doing = None
        now = self._now()
        if what != "watch":
            value = j["record"] if what.kind == "channels" else j["value"] if what.kind == "vars" else j["command"] if what.kind == "commands" else j
            if not what.known or what.value != value:
                what.known, what.value = True, value
                for f, _ in what.listeners:
                    self._calls.append((what, f, value))
        elif self._first:
            self._cursor = j["cursor"]
            self._reads = list(self._targets.values())
            self._next_at = now
        else:
            self._cursor = j["cursor"]
            changes = j.get("changes") or []
            ids = ["%s:%s" % (_KINDS.get(c["type"]), c.get("name") or c.get("id")) for c in changes]
            self._reads = [self._targets[i] for i in ids if i in self._targets]
            seconds = j.get("next_watch", 60)
            self._next_at = now + int(seconds * 1000)
            if not seconds and not changes and now - self._started_at < 1000:
                self._next_at = now + 250
        if not self._reads and self._probe is None:
            self._failures = 0

    def _failed(self, e):
        what, self._doing = self._doing, None
        self._cursor = None
        self._reads = []
        refused = 400 <= e.status < 500 and e.status != 429
        if self._probe is not None:
            if refused:  # this one is dropped, the rest goes on
                self._dropped = True
                self._targets.pop(what.kind + ":" + what.name, None)
                e = Error(e.status, e.code, "%s %s: %s" % ("variable" if what.kind == "vars" else what.kind[:-1], what.name, e.message))
                told = [error for _, error in what.listeners if error]
                for f in told:
                    self._calls.append((None, f, e))
                if not told:
                    self._report(e)
            return
        if refused:
            # Something followed has a wrong name, or there is no right to it: find out which.
            self._probe, self._refusal, self._dropped = list(self._targets.values()), e, False
            return
        self._back_off(e, self._failures > 0)  # one that is over at the next try is not worth telling

    def _probed(self):
        self._probe = None
        self._next_at = self._now()
        if not self._dropped:
            self._back_off(self._refusal, True)

    def _back_off(self, e, tell):
        if tell:
            self._report(e)
        ms = min(300000, 1000 << min(self._failures, 9))
        self._failures += 1
        self._next_at = self._now() + (e.retry_after * 1000 if e.retry_after else ms + ms * (self._random() % 1000) // 5000)

    def _report(self, e):
        if not self._errors:
            print("sandbox-kit:", e)
        for f in self._errors:
            self._calls.append((None, f, e))

    def _cut_wait(self):
        if self._doing == "watch":
            self._watch.cut()
            self._doing = None
        if not self._failures:
            self._next_at = self._now()

    def _stop_asking(self):
        self._watch.cut()
        self._doing = self._cursor = self._probe = None
        self._reads = []
        self._failures = 0
        self._next_at = self._now()

    # ---- Requests -------------------------------------------------------------------------------------

    def _get(self, path):
        return self._tries("GET", path, None, None)

    def _post(self, path, body):
        return self._tries("POST", path, json.dumps(body), "".join("%08x" % self._random() for _ in range(4)))

    def _tries(self, method, path, body, key):
        """Up to three times when no answer came or the server failed; with the same key it is done once."""
        i = 1
        while True:
            try:
                return self._once(method, path, body, key)
            except Error as e:
                if i >= _TRIES or 0 < e.status < 500 or (e.retry_after or 0) > 5:
                    raise
                self._sleep((e.retry_after or i) * 1000)
                i += 1

    def _once(self, method, path, body, key):
        http, end = self._http, self._now() + self.timeout_ms
        self._free()
        state = BUSY if http.request(method, path, body, self.key, key) else None
        while state == BUSY:
            state = http.poll()
            if state == BUSY:
                if self._now() > end:
                    http.cut()
                    raise Error(0, "timeout", "no answer in time")
                self._sleep(2)
        if state != DONE:
            raise Error(0, "network", http.error)
        return _answer(http)

    def _free(self):
        """Makes the connection free, when it is the one that waits."""
        if self._http is self._watch and self._doing:
            # What was on its way is asked again after this; the cursor stays, so no change is missed.
            what, self._doing = self._doing, None
            self._http.cut()
            if what != "watch":
                (self._reads if self._probe is None else self._probe).insert(0, what)


def _fits(want, values):
    if not isinstance(want, dict):
        return want(values)
    return all(k in values and values[k] == v for k, v in want.items())


def _answer(http):
    """The JSON of an answer; raises Error when it is not a success."""
    try:
        j = json.loads(http.answer)
    except ValueError:
        j = None
    good = 200 <= http.status < 300
    if good and isinstance(j, dict):
        return j
    j = j if isinstance(j, dict) else {}
    # A success that is not JSON did not come from the API (a captive portal, a proxy).
    raise Error(0 if good else http.status, j.get("error", "not_json"), j.get("message", "HTTP %d" % http.status), http.retry_after)


class Command:
    """A command that was sent. status: "queued", "delivered", "done", "failed" or "expired";
    result: what the device returned; and id, device, name, args, created, expires, delivered, finished_at."""

    def __init__(self, app, values):
        self._app = app
        self._update(values)

    def _update(self, v):
        self.id, self.device, self.name, self.status = v["id"], v["device"], v["name"], v["status"]
        self.args, self.result = v.get("args") or {}, v.get("result")
        self.created, self.expires, self.delivered, self.finished_at = v.get("created"), v.get("expires"), v.get("delivered"), v.get("finished")

    def __repr__(self):
        return "<Command %s %s to %s: %s>" % (self.id, self.name, self.device, self.status)

    def finished(self, timeout_ms=None):
        """Waits until the device has done it (or the command expired), and returns this command with its
        status and result. A device that is not active takes it at its next sync, up to a minute later.
        What else the app follows is told meanwhile. timeout_ms: raises Error after that (the command stays)."""
        app, problems = self._app, []
        if self.status in _ENDED:
            return self
        update = lambda v: self._update(v)  # one of its own, to forget only this one
        end = None if timeout_ms is None else app._now() + timeout_ms
        app._follow("commands", self.id, "/devices/%s/commands/%s" % (_part(self.device), _part(self.id)), update, problems.append)
        try:
            while self.status not in _ENDED:
                app.loop()
                if problems:
                    raise problems[0]
                if end is not None and app._now() >= end:
                    raise Error(0, "timeout", "not finished in time; it is %s" % self.status)
                app._sleep(5)
        finally:
            app.forget(update)
        return self
