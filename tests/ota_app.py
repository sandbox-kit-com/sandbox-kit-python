# What test_ota.py deploys; the words in capitals are filled in.
import sys
import time

print("APP VERSION", flush=True) if sys.implementation.name != "micropython" else print("APP VERSION")
BROKEN
from sandbox_kit.iot import Device
from sandbox_kit.iot_ota import Ota

device = Device("URL", hardware_id="ota-1", hardware="python", firmware_version="SAYS", batch_ms=0)
ota = Ota(device, "PUBLIC", on_restart=lambda: print("RESTARTING"))
device.on_error(lambda e: print("ERROR", e))
device.start()
while True:
    device.loop()
    if device.phase == "idle":
        time.sleep(0.002)
