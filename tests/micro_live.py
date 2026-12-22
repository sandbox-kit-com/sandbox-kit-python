"""Run by MicroPython (test_micropython.py): a device against a real server, until it has done a beep."""
import sys

sys.path.insert(0, __file__.rsplit("/", 1)[0] + "/../src")
from time import sleep_ms, ticks_diff, ticks_ms

from sandbox_kit.iot import Device

device = Device(sys.argv[1], hardware_id=sys.argv[2], hardware="mpy", store=sys.argv[3], verify=False)
device.on_hello(lambda name: print("HELLO", name, device.authentication))
device.on_error(lambda e: print("ERROR", e))
device.on_desired(lambda s: device.report({"led": s["led"]}) if "led" in s else None)


@device.on_command("beep")
def beep(args):
    print("BEEP", args["ms"])
    return {"beeped": args["ms"]}


device.start()
device.send("room", {"temperature": 21.5})
start, longest = ticks_ms(), 0
while ticks_diff(ticks_ms(), start) < int(sys.argv[4]) * 1000:
    waiting, t = device.phase == "waiting", ticks_ms()
    device.loop()
    if waiting and device.phase == "waiting":
        longest = max(longest, ticks_diff(ticks_ms(), t))
    sleep_ms(2)
print("LONGEST", longest)
