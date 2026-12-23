"""Remote updates (OTA) of a program that is one file. It works on boards with MicroPython and on a PC.

main.py, which stays as it is:

    from sandbox_kit import iot_ota
    iot_ota.run("app")              # runs app.py, or the newer one that came

app.py, which is what you deploy:

    from sandbox_kit.iot import Device
    from sandbox_kit.iot_ota import Ota

    device = Device("https://iot.sandbox-kit.com/v1/w/<ID>", firmware_version="1.0.0")
    ota = Ota(device, "<the public key on the Deployments screen>")
    device.run_forever()

A new program is checked, written beside the running one and started on trial. When it reaches the server it is
kept, and "done" is reported. When it stops, fails or does not get there in time, the one before comes back, and
reports "failed" and why.
"""

import binascii
import hashlib
import json
import os
import sys

from . import platform
from .http import BUSY, DONE, Error

_QUIET_MS = 30000  # nothing arrives: give up this download. A crowded Wi-Fi is quiet for seconds
_REPORT_MS = 10000  # how long a report may hold up the update
_RETRY_MS = 60000  # after a download that was cut: 1, 2, 4 ... 64 minutes

_running = None


def run(name="app", folder=None, trial_ms=180000):
    """Runs <name>.py. folder: where it is (known: that of main.py). trial_ms: how long a new program may take
    to reach the server."""
    global _running
    if folder is None:
        folder = "" if platform.MICRO else sys.path[0]
    _running = Program(name, folder, trial_ms)
    _running.start()


class Program:
    """The program that runs, the new one beside it, and what is known about them (<name>_ota.json):

        new     written; the next start is with it, on trial
        trial   it was started
        kept    it is good; it takes the place of the one before
        done    ... and that is not reported yet
        failed  the one before is back, and that is not reported yet
        bad     ... and it is reported: this deployment is not tried again
    """

    def __init__(self, name, folder="", trial_ms=180000):
        self.folder, self.name, self.trial_ms = folder, name, trial_ms
        path = folder + "/" + name if folder else name
        self.path, self.new, self._note = path + ".py", path + "_new.py", path + "_ota.json"
        self._file = None
        self.on_trial = False
        try:
            with open(self._note) as f:
                self.note = json.load(f)
        except (OSError, ValueError):
            self.note = {}

    @property
    def state(self):
        return self.note.get("state")

    def set(self, state, **more):
        self.note["state"] = state
        self.note.update(more)
        platform.write_file(self._note, json.dumps(self.note))

    def start(self):
        if self.state == "trial":
            self.set("failed")
        if self.state == "kept":
            self._settle()
        if self.state == "new":
            self.set("trial")
            self.on_trial = True
            platform.call_after(self.trial_ms, lambda: self.on_trial and self.go_back("it did not reach the server in time"))
        try:
            self._run(self.new if self.on_trial else self.path)
        except (KeyboardInterrupt, SystemExit):
            raise
        except Exception as e:
            if not self.on_trial:
                raise
            print("the new program failed:", repr(e))
            self.go_back(repr(e))
        if self.on_trial:
            self.go_back("it ended before it reached the server")

    def _run(self, path):
        if platform.MICRO:
            if self.folder and self.folder not in sys.path:
                sys.path.insert(0, self.folder)
            __import__(self.name + "_new" if self.on_trial else self.name)
        else:
            import runpy
            runpy.run_path(path, run_name="__main__")

    def keep(self):
        self.on_trial = False
        self.set("kept")
        self._settle()

    def _settle(self):
        # Power lost in between: the state is still "kept", and this goes on at the next start.
        try:
            os.stat(self.new)
        except OSError:
            pass
        else:
            platform.replace(self.new, self.path)
        self.set("done")

    def go_back(self, why):
        self.on_trial = False
        self.set("failed", why=str(why)[:200])
        platform.restart()

    # ---- Writing the new one. Each raises ValueError or OSError with what is wrong. -----------------

    def begin(self, size):
        self.abort()
        self._hash = hashlib.sha256()
        self._file = open(self.new, "wb")

    def write(self, data):
        if b"\0" in data:
            raise ValueError("it is not a Python program")
        self._hash.update(data)
        self._file.write(data)

    def end(self, sha256):
        self._file.close()
        self._file = None
        if binascii.hexlify(self._hash.digest()).decode() != sha256.lower():
            raise ValueError("the SHA-256 does not match")

    def abort(self):
        if self._file:
            self._file.close()
            self._file = None
            os.remove(self.new)


class Ota:
    """Updates for a device. device.loop() does the work."""

    def __init__(self, device, public_key, on_start=None, on_progress=None, on_restart=None, program=None):
        """public_key: of the workspace, on the Deployments screen. Only what is signed with its key is taken.
        on_start(version): may the update start now? False: ask again at the next sync (the battery is low,
        someone is using it...). on_progress(done, total): bytes. on_restart(): just before the restart; leave
        everything in a safe state."""
        self._program = program or _running
        if self._program is None:
            raise ValueError("start your program with iot_ota.run(\"app\") in main.py")
        if not device.firmware_version:
            raise ValueError("the device needs firmware_version=")
        self._key = binascii.a2b_base64(public_key)
        self._device = device
        self._on_start, self._on_progress, self._on_restart = on_start, on_progress, on_restart
        self._state = "idle"
        self._tries = self._not_before = self._since = self._done = 0
        self._offer = {}
        self._wrong = self._told = self._refused = None
        note, state = self._program.note, self._program.state
        if self._program.on_trial and note.get("version") != device.firmware_version:
            # It would be offered the same update again and again.
            self._program.go_back("the new program says it is %s, not %s (firmware_version)" % (device.firmware_version, note.get("version")))
        if state == "done":
            device.firmware_status("done", note["version"])
            self._told = "reported"
        elif state == "failed":
            device.firmware_status("failed", note["version"], note.get("why") or "the new program restarted before it reached the server")
            self._refused, self._told = note["deployment"], "bad"
        elif state == "bad":
            self._refused = note["deployment"]
        device._addon = self
        device.on_firmware(self._offered)

    @property
    def on_trial(self):
        """The program running now is new, and has not reached the server yet."""
        return self._program.on_trial

    @property
    def busy(self):
        """An update is on its way, or this is a new program on trial: a device that sleeps stays awake and
        calls device.loop() until this is False."""
        return self._state != "idle" or self._program.on_trial

    def _offered(self, f):
        """The server has a program for this device, other than the one it runs. It says so at every sync."""
        now = self._device._now()
        if self._state != "idle" or self._program.on_trial or self._told:
            return
        if f["deployment"] != self._offer.get("deployment"):
            self._tries = self._not_before = 0
        if now < self._not_before or f["deployment"] == self._refused:
            return
        if self._on_start and not self._on_start(f["version"]):
            return
        self._offer = f
        # The signature is of the SHA-256, so it is known before anything is downloaded.
        if not self._genuine():
            self._refuse("the signature is not of this workspace (check the public key)")
            return
        self._device.firmware_status("downloading", f["version"])
        self._state, self._since = "asked", now

    def _genuine(self):
        platform.tidy()
        from .ed25519 import verify  # only now: a device that gets no update does not need it
        try:
            return verify(self._key, binascii.a2b_base64(self._offer["signature"]), binascii.unhexlify(self._offer["sha256"]))
        except ValueError:
            return False
        finally:
            verify = None
            platform.tidy("ed25519")

    def _refuse(self, why):
        """It will not work the next time either."""
        self._program.abort()
        self._refused, self._state = self._offer["deployment"], "idle"
        self._device.firmware_status("failed", self._offer["version"], str(why))
        self._device._tell("error", Error(0, "firmware", "%s was not installed: %s" % (self._offer["version"], why)))

    def _later(self, why):
        self._program.abort()
        self._state = "idle"
        self._not_before = self._device._now() + self._device._jitter(_RETRY_MS << min(self._tries, 6))
        self._tries += 1
        self._device._tell("error", Error(self._device._http.status, "firmware", "the download did not finish, and is tried again later: " + why))

    # ---- Called by the device ------------------------------------------------------------------------

    def loop(self):
        """True: the connection is in use here; the device waits."""
        if self._state == "idle":
            return False
        device, http = self._device, self._device._http
        now = device._now()
        if self._state == "loading":
            before = self._done
            state = http.poll()
            if state == DONE:
                self._loaded()
            elif state != BUSY:
                if self._wrong:
                    self._refuse(self._wrong)
                else:
                    self._later(http.error)
            elif self._done != before:
                self._since = now
            elif now - self._since > _QUIET_MS:
                http.cut()
                self._later("nothing arrives any more")
            return True
        # The report goes up first, if it can.
        if device._batch is not None or (device._has_uploads() and now - self._since < _REPORT_MS):
            return False
        if self._state == "asked":
            self._load()
            return True
        if self._on_restart:
            self._on_restart()
        device.stop()
        platform.restart()
        return True

    def _load(self):
        self._done, self._wrong = 0, None
        try:
            self._program.begin(self._offer["size"])
        except OSError as e:
            self._refuse("it could not be written: %s" % (e,))
            return
        platform.tidy()
        self._state, self._since = "loading", self._device._now()
        if not self._device._http.request("GET", "/device/firmware?download=1", token=self._device._temporary, sink=self._take):
            self._later(self._device._http.error)

    def _take(self, data):
        self._done += len(data)
        try:
            if self._done > self._offer["size"]:
                raise ValueError("it is longer than announced")
            self._program.write(data)
        except (OSError, ValueError) as e:
            self._wrong = str(e)
            return False
        platform.tidy()  # or the pieces fill the memory that the rest needs to arrive
        if self._on_progress:
            self._on_progress(self._done, self._offer["size"])
        return True

    def _loaded(self):
        status = self._device._http.status
        if status != 200:
            if status == 401:
                self._device._temporary = None  # it ended: hello, then again
            self._later("HTTP %d" % status)
            return
        try:
            if self._done != self._offer["size"]:
                raise ValueError("it is shorter than announced")
            self._program.end(self._offer["sha256"])
            self._program.set("new", deployment=self._offer["deployment"], version=self._offer["version"], why=None)
        except (OSError, ValueError) as e:
            self._refuse(e)
            return
        self._device.firmware_status("installing", self._offer["version"])
        self._state, self._since = "installed", self._device._now()

    def answered(self, sync):
        device = self._device
        if self._told and sync and not device._has_uploads():
            self._program.set(self._told)
            self._told = None
        if not self._program.on_trial:
            return
        if not sync:
            # Do not wait for the next one: the sync is what the next update comes with.
            if device._temporary:
                device._next_at = device._now()
            return
        self._program.keep()
        device.firmware_status("done", self._program.note["version"])
        self._told = "reported"

    def stop(self):
        if self._state == "loading":
            self._device._http.cut()
            self._program.abort()
            self._state = "idle"
