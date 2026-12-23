import gc
from time import sleep_ms, ticks_diff, ticks_ms

print("APP VERSION")
BROKEN
from join import settings, system
from sandbox_kit.iot import Device
from sandbox_kit.iot_ota import Ota

device = Device(settings["url"], ca=settings.get("ca"), firmware_version="VERSION")
ota = Ota(device, settings["key"], on_restart=lambda: print("RESTARTING longest=%d" % longest, system()))
device.on_hello(lambda name: print("HELLO", name, ota.on_trial))
device.on_firmware(lambda f: print("OFFER", f["version"], gc.mem_free(), system()))
device.on_error(lambda e: print("ERROR", e))
device.start()
longest = 0
while True:
    t = ticks_ms()
    device.loop()
    if ota.busy:
        longest = max(longest, ticks_diff(ticks_ms(), t))
    sleep_ms(2)
