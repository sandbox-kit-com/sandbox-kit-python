"""A device: python examples/lamp.py https://iot.sandbox-kit.com/v1/w/<ID>
Create a channel "room" first. The lamp is a line on the screen."""
import random
import sys
import time

from sandbox_kit.iot import Device

device = Device(sys.argv[1], hardware_id="my-first-lamp", hardware="python", store="token.txt")


@device.on_desired
def desired(state):
    print("LED", state.get("led"))
    device.report({"led": state.get("led")})


@device.on_command("beep")
def beep(args):
    print("beep!")
    return {"beeped": True}


device.on_hello(lambda name: print("this device is", name))
device.on_error(print)
last = 0


def measure():
    global last
    if time.time() - last >= 10:
        last = time.time()
        device.send("room", {"temperature": round(20 + random.random() * 5, 1)})


device.run_forever(measure)
