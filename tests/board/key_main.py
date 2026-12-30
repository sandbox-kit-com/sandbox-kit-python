# Runs on the board (test_board.py): a device that signs its hello.
import gc
from time import sleep_ms, ticks_diff, ticks_ms

from join import settings, system
from sandbox_kit import iot_key
from sandbox_kit.iot import Device

start = ticks_ms()
iot_key._times(12345678901234567890)
print("TIMES", ticks_diff(ticks_ms(), start), "ms")
device = Device(settings["url"], ca=settings.get("ca"), key=iot_key.Key())
device.on_hello(lambda name: print("HELLO", name, device.authentication, gc.mem_free(), system()))
device.on_error(lambda e: print("ERROR", e.status, e.code, e.message, system()))
device.start()
said, longest = ticks_ms(), 0
while True:
    t = ticks_ms()
    device.loop()
    longest = max(longest, ticks_diff(ticks_ms(), t))
    if ticks_diff(t, said) > 3000:
        said = t
        device.send("room", {"longest": longest})
        print("LONGEST", longest, "ms", system())
        longest = 0
    sleep_ms(2)
