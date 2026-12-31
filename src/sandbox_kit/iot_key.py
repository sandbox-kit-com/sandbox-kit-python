"""IoT Sandbox Kit: a key instead of a device token. The device signs its hello, so nothing secret is ever sent.

    from sandbox_kit.iot import Device
    from sandbox_kit.iot_key import Key

    device = Device("https://iot.sandbox-kit.com/v1/w/<ID>", hardware_id="my-first-lamp", key=Key("lamp.pem"))

The private key is made at the first hello and stays in that file. The server is told the public one; from the
moment authentication is added on the screen (or with a provisioning token), only who has the key is this device.
ECDSA on P-256, made of plain numbers: works on every board, and takes a moment on a small one.
"""

import hashlib
import json
import os
import time
from binascii import a2b_base64, b2a_base64, hexlify

from . import platform
from .http import BUSY, DONE

_P = 2 ** 256 - 2 ** 224 + 2 ** 192 + 2 ** 96 - 1
_N = 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551
_G = (0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296,
      0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5)
_CURVE = b"\x06\x08\x2a\x86\x48\xce\x3d\x03\x01\x07"
_KIND = b"\x30\x13\x06\x07\x2a\x86\x48\xce\x3d\x02\x01" + _CURVE


def _times(k):
    """k * G, for k from 2 on. Always 257 bits long: how long it takes does not tell how large k is."""
    k += _N
    if not k >> 256:
        k += _N
    p, (gx, gy) = _P, _G
    x, y, z = gx, gy, 1
    for i in range(255, -1, -1):
        zz = z * z % p
        yy = y * y % p
        s = 4 * x * yy % p
        m = 3 * (x - zz) * (x + zz) % p
        z = 2 * y * z % p
        x = (m * m - 2 * s) % p
        y = (m * (s - x) - 8 * yy * yy) % p
        if k >> i & 1:
            zz = z * z % p
            h = (gx * zz - x) % p
            r = (gy * zz * z - y) % p
            hh = h * h % p
            hhh = h * hh % p
            v = x * hh % p
            x = (r * r - hhh - 2 * v) % p
            y = (r * (v - x) - y * hhh) % p
            z = z * h % p
    i = pow(z, p - 2, p)
    return x * i * i % p, y * i * i * i % p


def _sha(data):
    return hashlib.sha256(data).digest()


def _number(n):
    b = n.to_bytes(33, "big")
    while len(b) > 1 and b[0] == 0 and b[1] < 128:
        b = b[1:]
    return b"\x02" + bytes([len(b)]) + b


def _pem(kind, der):
    text = b2a_base64(der).decode().strip()
    lines = [text[i:i + 64] for i in range(0, len(text), 64)]
    return "-----BEGIN %s-----\n%s\n-----END %s-----\n" % (kind, "\n".join(lines), kind)


class Key:
    def __init__(self, path="sandbox_kit_key.pem"):
        """path: the file of the private key (PEM, P-256). Made at the first use when it is not there."""
        self.path = path
        self._secret = self._public = None
        self._unknown = self._introduced = self._replayed = False

    def _load(self):
        if self._public:
            return
        try:
            with open(self.path) as f:
                text = f.read()
        except OSError as e:
            if e.args[0] != 2:  # there, but not to be read: another key would be another device
                raise
            text = None
        if text is None:
            # Made only now, when the network is up: the radio of an ESP32 is what its chance comes from.
            secret = 2 + int.from_bytes(os.urandom(48), "big") % (_N - 2)
            self._write(_pem("PRIVATE KEY", b"\x30\x41\x02\x01\x00" + _KIND + b"\x04\x27\x30\x25\x02\x01\x01\x04\x20" + secret.to_bytes(32, "big")))
        else:
            lines = [x.strip() for x in text.split("\n")]
            der = a2b_base64("".join(x for x in lines if not x.startswith("---"))) if "PRIVATE KEY" in text else b""
            at = der.find(b"\x02\x01\x01\x04\x20")
            if at < 0 or der.find(_CURVE) < 0:
                raise ValueError("%s is not a private key (PEM, P-256)" % self.path)
            secret = int.from_bytes(der[at + 5:at + 37], "big")
        x, y = _times(secret)
        self._public = b"\x30\x59" + _KIND + b"\x03\x42\x00\x04" + x.to_bytes(32, "big") + y.to_bytes(32, "big")
        self._secret = secret

    def _write(self, text):
        if hasattr(os, "chmod"):
            open(self.path + ".new", "w").close()
            os.chmod(self.path + ".new", 0o600)
        platform.write_file(self.path, text)

    @property
    def public_key(self):
        """The public key, as PEM."""
        self._load()
        return _pem("PUBLIC KEY", self._public)

    @property
    def fingerprint(self):
        """SHA-256 of the public key: how the server finds it."""
        self._load()
        return hexlify(_sha(self._public)).decode()

    def sign(self, message):
        """The signature of bytes (ECDSA with SHA-256), in DER."""
        self._load()
        h = _sha(message)
        d, e = self._secret, int.from_bytes(h, "big")
        while True:
            # From the secret and the message too: never the same for two messages, even if chance is poor.
            k = int.from_bytes(_sha(d.to_bytes(32, "big") + os.urandom(32) + h), "big") % _N
            if k > 1:
                r = _times(k)[0] % _N
                s = pow(k, _N - 2, _N) * (e + r * d) % _N
                if r and s:
                    both = _number(r) + _number(s)
                    return b"\x30" + bytes([len(both)]) + both

    # ---- What Device asks for -----------------------------------------------------------------------

    def _introduce(self, body):
        """The server does not know the key: this hello tells it, and has no signature."""
        self._introduced, self._unknown = self._unknown, False
        if self._introduced:
            body["public_key"] = self.public_key
        return self._introduced

    def _headers(self, device, path, text):
        """The signature of a request; None when the server does not tell the time, which is part of it."""
        http = device._http
        if device._offset is None and not self._ask_time(device, http):
            return None
        now = "%d" % (device.epoch_ms() // 1000)
        signature = self.sign(("POST\n%s%s\n%s\n" % (http.base, path, now)).encode() + hexlify(_sha(text.encode())))
        return "%s\r\nX-Signature-Time: %s\r\nX-Signature: %s\r\n" % (self._identity(device.epoch_ms()), now, b2a_base64(signature).decode().strip())

    def _identity(self, now):
        return "X-Device-Key: " + self.fingerprint

    def _ask_time(self, device, http):
        asked, base = device._now(), http.base
        http.base = ""  # the time is not in the workspace
        ok = http.request("GET", "/v1/time")
        http.base = base
        while ok and http.poll() == BUSY:
            if device._now() - asked > 15000:
                http.cut()
                return False
            time.sleep(0.002)
        if not ok or http.poll() != DONE or http.status != 200:
            return False
        try:
            device._offset = json.loads(http.answer)["epoch_ms"] - (asked + device._now()) // 2
        except (ValueError, KeyError, TypeError):
            return False
        return True

    def _refused(self, device, message):
        """True: say hello again at once."""
        # The connection was cut before the answer, and the same request went again: sign another one.
        replayed = message.startswith("this signature was already used") and not self._replayed
        self._replayed = replayed
        if replayed:
            return True
        self._unknown = message.startswith("no registered")
        if not self._unknown:
            device._offset = None  # perhaps the clock was set: ask for the time again
        return self._unknown

    def _taken(self):
        self._replayed = False
        return self._introduced

    def _ready(self, device):
        """The answer to a hello has been taken, and the connection is free."""
