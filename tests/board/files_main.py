# Runs on the board (test_board.py): a device that sends a picture when asked, and reads it back.
import gc
import hashlib
from time import sleep_ms, ticks_diff, ticks_ms

from join import settings, system
from sandbox_kit.iot import Device
from sandbox_kit.iot_files import Files

device = Device(settings["url"], ca=settings.get("ca"))
files = Files(device)
SIZE = 30000
want = hashlib.sha256()
with open("shot.jpg", "wb") as f:  # in the flash: in the memory it would leave too little for https://
    for i in range(0, SIZE, 1000):
        piece = bytes((j * 7 + j // 251) & 255 for j in range(i, i + 1000))
        want.update(piece)
        f.write(piece)
want, piece = want.digest(), None
device.on_hello(lambda name: print("HELLO", name))
device.on_error(lambda e: print("ERROR", e.status, e.code, e.message, system()))


@device.on_command("photo")
def take(args):
    for _ in range(5):
        start = ticks_ms()
        with open("shot.jpg", "rb") as f:
            file = files.put("cam1/latest.jpg", f)
        print("PUT", file["version"], file["size"], ticks_diff(ticks_ms(), start), "ms", gc.mem_free(), system())
    h, start = hashlib.sha256(), ticks_ms()
    files.get("cam1/latest.jpg", write=h.update)
    same = h.digest() == want
    print("GET", same, ticks_diff(ticks_ms(), start), "ms", gc.mem_free(), system())
    return {"version": file["version"], "same": same}


device.start()
said = ticks_ms()
while True:
    device.loop()
    if ticks_diff(ticks_ms(), said) > 10000:
        said = ticks_ms()
        print("STATS", device.phase, "next in", (device._next_at - device._now()) // 1000, "s", system())
    sleep_ms(2)
