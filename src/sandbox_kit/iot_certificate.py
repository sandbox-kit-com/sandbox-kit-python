"""IoT Sandbox Kit: a certificate for the key of a device.

    from sandbox_kit.iot import Device
    from sandbox_kit.iot_certificate import CertifiedKey

    device = Device("https://iot.sandbox-kit.com/v1/w/<ID>", hardware_id="my-first-lamp",
                    key=CertifiedKey("lamp.pem", "lamp.crt"))

A key says "the same as before"; a certificate is what an authority says about the key, and it ends some day.
Once the device is authenticated it sends a request (CSR), the authority of the workspace signs it for one year,
and from the next hello on the device shows the certificate. It gets the next one after two thirds of the time.
When the certificate is refused or has ended, the device says hello with its key as before and gets another.
"""

import json
import time
from binascii import a2b_base64, hexlify

from . import platform
from .http import BUSY, DONE, Error
from .iot import _epoch
from .iot_key import Key, _pem, _sha

_QUIET_MS = 15000


def _der(tag, *parts):
    content = b"".join(parts)
    n = len(content)
    size = bytes([n]) if n < 128 else bytes([0x81, n]) if n < 256 else bytes([0x82, n >> 8, n & 255])
    return bytes([tag]) + size + content


def _request(key, name):
    """A CSR (PEM) for the key."""
    who = _der(0x30, _der(0x31, _der(0x30, b"\x06\x03\x55\x04\x03", _der(0x0c, name.encode()))))
    asked = _der(0x30, b"\x02\x01\x00", who, key._public, b"\xa0\x00")
    signature = _der(0x03, b"\x00", key.sign(asked))
    return _pem("CERTIFICATE REQUEST", _der(0x30, asked, _der(0x30, b"\x06\x08\x2a\x86\x48\xce\x3d\x04\x03\x02"), signature))


def _read(text):
    """(fingerprint, from, to) of a certificate, times in epoch milliseconds."""
    lines = [x.strip() for x in text.split("\n")]
    der = a2b_base64("".join(x for x in lines if not x.startswith("---"))) if "END CERTIFICATE-" in text else b""
    at = der.find(b"\x17\x0d")  # the two times stand side by side
    while at >= 0 and der[at + 15:at + 17] != b"\x17\x0d":
        at = der.find(b"\x17\x0d", at + 1)
    if at < 0:
        raise ValueError("not a certificate (PEM)")

    def when(i):
        t = der[i:i + 12].decode()
        return _epoch("20%s-%s-%sT%s:%s:%s" % tuple(t[k:k + 2] for k in range(0, 12, 2)))
    return hexlify(_sha(der)).decode(), when(at + 2), when(at + 17)


class CertifiedKey(Key):
    def __init__(self, path="sandbox_kit_key.pem", certificate="sandbox_kit_key.crt"):
        """path: the file of the private key. certificate: the file of its certificate. Both are made when they are not there."""
        Key.__init__(self, path)
        self.certificate = certificate
        self._mine = None  # (fingerprint, from, to)
        self._shown = False
        try:
            with open(certificate) as f:
                self._mine = _read(f.read())
        except OSError as e:
            if e.args[0] != 2:
                raise
        except ValueError:
            pass  # cut while it was written, for example: another one is asked for

    @property
    def expires(self):
        """When the certificate ends (epoch milliseconds); None without one."""
        return self._mine and self._mine[2]

    def _identity(self, now):
        self._shown = bool(self._mine) and self._mine[1] <= now < self._mine[2]
        return "X-Device-Cert: " + self._mine[0] if self._shown else Key._identity(self, now)

    def _refused(self, device, message):
        if self._shown and any(message.startswith(x) for x in ("no registered", "the certificate", "the signature")):
            self._mine = None  # ended, revoked, or of another key: with the key as before
            return True
        return Key._refused(self, device, message)

    def _ready(self, device):
        """After a hello: asks for a certificate when it is time. The device stands still meanwhile."""
        if device.authentication == "none" or not device._temporary:
            return
        now = device.epoch_ms()
        if self._mine and now < self._mine[1] + (self._mine[2] - self._mine[1]) // 3 * 2:
            return
        try:
            self._load()
            text = self._ask(device, _request(self, device.name))
            # Used even when it cannot be kept: then one is asked for at each start, not at each hello.
            self._mine = _read(text)
            platform.write_file(self.certificate, text)
        except Error as e:
            device._tell("error", e)
        except (OSError, ValueError, KeyError) as e:
            device._tell("error", Error(0, "certificate", "the certificate could not be had or kept: %s" % (e,)))

    def _ask(self, device, csr):
        http = device._http
        if not http.post("/device/certificate", json.dumps({"csr": csr}), device._temporary, device._key()):
            raise Error(0, "network", http.error)
        since = device._now()
        while http.poll() == BUSY:
            if device._now() - since > _QUIET_MS:
                http.cut()
                raise Error(0, "timeout", "no answer in time")
            time.sleep(0.002)
        if http.poll() != DONE:
            raise Error(0, "network", http.error)
        try:
            j = json.loads(http.answer)
        except ValueError:
            j = {}
        if not 200 <= http.status < 300:
            raise Error(http.status, j.get("error", "not_json"), j.get("message", "HTTP %d" % http.status))
        return j["certificate"]
