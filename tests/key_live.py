"""A device that signs its hello, against a real server (test_key.py): URL, hardware ID, file of the key,
provisioning token or "-". Prints each hello and error, and sends values until it is authenticated."""
import sys

sys.path.insert(0, __file__.rsplit("/", 1)[0] + "/../src")
import time

from sandbox_kit.iot import Device
from sandbox_kit.iot_key import Key

url, hardware, path, token = sys.argv[1:5]
device = Device(url, hardware_id=hardware, hardware="test", key=Key(path), provisioning_token=None if token == "-" else token)
device.on_error(lambda e: print("ERROR", e.status, e.code, e.message))


@device.on_hello
def hello(name):
    print("HELLO", name, device.authentication)


device.start()
end, at = time.time() + 40, 0
while time.time() < end and not (device.authentication in ("key", "token") and device._temporary and not device._has_uploads()):
    if device.phase == "idle" and device._not_before - device._now() > 60000:
        break  # refused
    if device.name and time.time() > at:
        at = time.time() + 1
        device.send("room", {"temperature": 21.5})
    device.loop()
    time.sleep(0.005)
print("END", device.authentication)
