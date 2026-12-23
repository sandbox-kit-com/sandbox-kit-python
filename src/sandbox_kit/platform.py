"""What differs from board to board, in one place. The rest of the library and your program do not
see it.

              Python on a PC         MicroPython on ESP32, RP2040...
the clock     time.monotonic()       time.ticks_ms()
the time      it knows               set from the server before https://, when it does not know
the ID        the program sets one   machine.unique_id()
the model     the program sets one   the name of the port or chip
chance        os.urandom()           os.urandom()
the token     a file of yours        NVS on ESP32, a file elsewhere
"""

import gc
import os
import sys

try:
    from time import ticks_diff, ticks_ms
except ImportError:
    ticks_ms = None
import time

MICRO = sys.implementation.name == "micropython"


class Clock:
    """Milliseconds that only go up (MicroPython's start over after days: here they do not)."""

    def __init__(self):
        self._last = ticks_ms() if ticks_ms else 0
        self._total = 0

    def __call__(self):
        if not ticks_ms:
            return int(time.monotonic() * 1000)
        now = ticks_ms()
        self._total += ticks_diff(now, self._last)
        self._last = now
        return self._total


def random32():
    return int.from_bytes(os.urandom(4), "big")


def board_id():
    """A value that tells this board from others, the same after a restart; None when unknown."""
    try:
        from machine import unique_id
    except ImportError:
        return None
    return ":".join("%02x" % b for b in unique_id())


def board_model():
    """The model, for example "esp32-s3" or "rp2"; None on a PC."""
    if not MICRO:
        return None
    name = (os.uname().machine if hasattr(os, "uname") else "").lower()
    at = name.rfind("esp32")
    if at >= 0:
        rest = "".join(c for c in name[at + 5:].split(" ")[0] if c.isalpha() or c.isdigit())
        return "esp32-" + rest if rest else "esp32"
    return sys.platform


def clock_is_set():
    """A board without a battery starts in the year 2000 (or 1970), when no certificate is valid yet."""
    return not MICRO or time.gmtime()[0] >= 2025


def set_clock(epoch):
    """epoch: seconds since 1970, UTC."""
    from machine import RTC
    if time.gmtime(0)[0] == 2000:
        epoch -= 946684800
    y, mo, d, h, mi, s, wd, _ = time.gmtime(epoch)[:8]
    RTC().datetime((y, mo, d, wd, h, mi, s, 0))


def write_file(path, text):
    """Written beside it first: power lost while writing leaves the older one."""
    with open(path + ".new", "w") as f:
        f.write(text)
    replace(path + ".new", path)


def replace(source, target):
    try:
        os.rename(source, target)
    except OSError:  # some file systems do not write over
        try:
            os.remove(target)
        except OSError:
            pass
        os.rename(source, target)


def tidy(module=None):
    """On a board: gives memory back to the system, which TLS and the Wi-Fi need. MicroPython takes more of it
    while it calculates, and lets go of it only here. module: one of this package that is done with."""
    if not MICRO:
        return
    if module:
        package = __name__.rsplit(".", 1)[0]
        sys.modules.pop(package + "." + module, None)
        if hasattr(sys.modules[package], module):
            delattr(sys.modules[package], module)
    gc.collect()


# How this program was started. Taken now: while runpy runs another file, sys.argv[0] is that file (and Python 3.9
# has no sys.orig_argv).
_command = None if MICRO else getattr(sys, "orig_argv", [sys.executable] + sys.argv)


def restart():
    if MICRO and sys.platform not in ("linux", "darwin", "win32"):
        import machine
        machine.reset()
    if MICRO:
        sys.exit(75)  # the MicroPython of a PC cannot start itself again
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(sys.executable, _command)


def call_after(ms, f):
    """Calls f once, also when the program hangs in a loop that sleeps. f has to check whether it is still wanted:
    there is no taking it back."""
    if not MICRO:
        import threading
        t = threading.Timer(ms / 1000, f)
        t.daemon = True
        t.start()
        return t
    try:
        from machine import Timer
    except ImportError:
        return None
    for number in (-1, 3, 1, 0):  # -1: made of software, where the board has that
        try:
            t = Timer(number)
            t.init(mode=Timer.ONE_SHOT, period=ms, callback=lambda _: f())
            return t
        except (ValueError, OSError):
            pass
    return None


class FileStore:
    """Keeps the device token in a file, with the workspace it is for."""

    def __init__(self, path):
        self.path = path

    def load(self, workspace):
        try:
            with open(self.path) as f:
                lines = f.read().split("\n")
        except OSError:
            return None
        return lines[1] if len(lines) > 1 and lines[0] == workspace else None

    def save(self, workspace, token):
        """None: forget it. Raises OSError when it could not be kept."""
        write_file(self.path, workspace + "\n" + (token or "") + "\n")


class NvsStore:
    """Keeps the device token in the NVS of an ESP32."""

    def __init__(self):
        from esp32 import NVS
        self._nvs = NVS("sandboxkit")

    def load(self, workspace):
        buffer = bytearray(160)
        try:
            text = bytes(buffer[:self._nvs.get_blob("iot", buffer)]).decode()
        except OSError:
            return None
        kept, _, token = text.partition("\n")
        return token or None if kept == workspace else None

    def save(self, workspace, token):
        self._nvs.set_blob("iot", (workspace + "\n" + (token or "")).encode())
        self._nvs.commit()


def board_store():
    """Where this board keeps the device token; None on a PC, where the program names a file."""
    if not MICRO or sys.platform in ("linux", "darwin", "win32"):
        return None
    try:
        return NvsStore()
    except ImportError:
        return FileStore("sandbox_kit_token")
