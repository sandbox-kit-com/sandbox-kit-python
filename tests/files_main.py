"""Run by Python and by MicroPython (test_files.py, test_micropython.py), against the server of the tests or a
real one: a device and an app put, read, list and delete files. The key comes in the environment."""
import hashlib
import os
import sys

sys.path.insert(0, __file__.rsplit("/", 1)[0] + "/../src")
from sandbox_kit.http import Error
from sandbox_kit.iot import WAITING, Device
from sandbox_kit.iot_app import App
from sandbox_kit.iot_files import Files

url, folder = sys.argv[1:3]
device = Device(url, hardware_id=folder, hardware="test", verify=False)
app = App(url, key=os.getenv("SANDBOX_KIT_KEY"), verify=False)
errors = []
device.on_error(lambda e: errors.append(str(e)))
device.start()
photo = bytes((i * 7 + i // 251) & 255 for i in range(200000))
for who, files in (("device", Files(device)), ("app", Files(app))):
    name = folder + "/" + who + ".jpg"
    put = files.put(name, photo, meta={"by": who, "place": "店"})
    assert (put["name"], put["version"], put["type"], put["size"]) == (name, 1, "image/jpeg", len(photo)), put
    assert put["meta"] == {"by": who, "place": "店"}, put
    assert files.get(name) == photo
    if who == "device":
        while device.phase != WAITING and len(sys.argv) < 4:
            device.loop()
    assert files.put(name, "二つ目", type="text/plain")["version"] == 2
    assert files.get(name).decode() == "二つ目"
    info = files.info(name)
    assert (info["version"], info["type"], info["size"]) == (2, "text/plain", 9), info
    assert files.get(name, version=1) == photo or len(sys.argv) < 4  # the server of the tests keeps no old ones
    with open(sys.argv[0] + "." + folder, "wb") as f:
        f.write(photo)
    with open(sys.argv[0] + "." + folder, "rb") as f:
        assert files.put(name, f)["size"] == len(photo)
    os.remove(sys.argv[0] + "." + folder)
    h = hashlib.sha256()
    sizes = []
    assert files.get(name, write=lambda data: (h.update(data), sizes.append(len(data)))) is None
    assert h.digest() == hashlib.sha256(photo).digest() and sum(sizes) == len(photo) and max(sizes) <= 8192, max(sizes)
    assert [f["name"] for f in files.list(prefix=folder + "/", limit=10)[0]] == [name]
    try:
        files.put(name, bytes(262145))
        raise AssertionError("too large, and taken")
    except Error as e:
        assert (e.status, e.code) == (413, "too_large"), e
    files.delete(name)
    try:
        files.get(name)
        raise AssertionError("deleted, and still there")
    except Error as e:
        assert (e.status, e.code) == (404, "not_found"), e
    print("OK", who)
device.stop()
app.close()
assert not errors, errors
print("PASSED")
