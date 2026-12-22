"""Run by Python and by MicroPython (test_live.py, test_micropython.py): an app and a device against a real
server. The key comes in the environment, so that it is not in the list of processes."""
import os
import sys
import time

sys.path.insert(0, __file__.rsplit("/", 1)[0] + "/../src")
from sandbox_kit.iot import Device
from sandbox_kit.iot_app import App

url, name = sys.argv[1:3]
number = int(name.split("-")[-1]) % 100000
device = Device(url, hardware_id=name, hardware="test", verify=False)
app = App(url, key=os.getenv("SANDBOX_KIT_KEY"), verify=False)
errors, leds, temperatures, modes = [], [], [], []
device.on_error(errors.append)
app.on_error(errors.append)
device.on_desired(lambda s: device.report({"led": s["led"]}) if "led" in s else None)
device.on_command("beep", lambda args: {"beeped": args["ms"]})


@device.on_command("break")
def broken(args):
    raise RuntimeError("no buzzer")


def until(what, check, seconds=70):
    end = time.time() + seconds
    while not check():
        assert time.time() < end, (what, [str(e) for e in errors])
        device.loop()
        app.loop()
        time.sleep(0.005)
    print("OK", what)


def finished(command):
    until(command.name, lambda: app.get_command(device.name, command.id).status in ("done", "failed"))
    return command.finished()


device.start()
until("hello", lambda: device.name)
app.on_state(device.name, lambda s: leds.append(s["reported"].get("led")))
app.on_record("room", lambda r: temperatures.append(r["values"].get("temperature")) if r else None)
app.on_variable("mode", modes.append)
until("the state of now", lambda: leds)
device.send("room", {"temperature": number})
until("a record", lambda: number in temperatures)
app.set_variable("mode", name)
until("a variable", lambda: name in modes)
app.set_desired(device.name, {"led": "on"})
until("the LED", lambda: leds[-1] == "on")
c = finished(app.command(device.name, "beep", {"ms": 100}))
assert (c.status, c.result) == ("done", {"beeped": 100}), c
c = finished(app.command(device.name, "break"))
assert (c.status, c.result) == ("failed", {"message": "no buzzer"}), c
app.send("room", {"temperature": number + 1})
until("a record of the app", lambda: number + 1 in temperatures)
assert [r["values"] for r in app.all_records("room", device=device.name)] == [{"temperature": number}]
app.close()
device.stop()
assert not errors, [str(e) for e in errors]
print("PASSED")
