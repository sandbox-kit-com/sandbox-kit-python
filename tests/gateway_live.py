"""A gateway with two children, against a real server (test_gateway.py): URL, hardware ID. Prints what comes down."""
import sys

sys.path.insert(0, __file__.rsplit("/", 1)[0] + "/../src")
import time

from sandbox_kit.iot import Device
from sandbox_kit.iot_gateway import Gateway

url, hardware = sys.argv[1:3]
device = Device(url, hardware_id=hardware, hardware="test")
gateway = Gateway(device)
device.on_error(lambda e: print("ERROR", e.status, e.code, e.message))
one, two = gateway.child(hardware + "-1", hardware="thermo"), gateway.child(hardware + "-2", hardware="thermo")
assert gateway.child(hardware + "-1") is one


@one.on_command("beep")
def beep(args):
    print("BEEP", args["ms"])
    return {"beeped": args["ms"]}


@two.on_desired
def desired(state):
    print("DESIRED", state)
    if "led" in state:
        two.report({"led": state["led"]})


device.on_hello(lambda name: print("HELLO", name))
# Said before there is a connection: it keeps the time it was heard.
for n in range(3):
    one.send("room", {"n": n})
    two.send("room", {"n": n + 10})
one.event("button.pressed", {"n": 1})
device.start()
end, told = time.time() + int(sys.argv[3]), False
while time.time() < end:
    device.loop()
    if two.name and not told and not device._has_uploads():
        told = True
        print("CHILDREN", one.name, two.name)
        device.active()
    time.sleep(0.005)
