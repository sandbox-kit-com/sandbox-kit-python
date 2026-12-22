# Runs on the board (test_board.py): a device.
import gc
from time import sleep_ms, ticks_diff, ticks_ms

from join import settings, system
from sandbox_kit.iot import Device

print("MEMORY", gc.mem_free(), system())

device = Device(settings["url"], ca=settings.get("ca"))
device.on_hello(lambda name: print("HELLO", name, device.authentication, device.hardware))
device.on_device_token(lambda token: print("TOKEN saved"))
device.on_error(lambda e: print("ERROR", e.status, e.code, e.message if not e.status else "", system()))


@device.on_desired
def desired(state):
    if "led" in state:
        print("LED", state["led"])
        device.report({"led": state["led"]})


@device.on_command("beep")
def beep(args):
    print("BEEP", args["ms"])
    return {"beeped": args["ms"]}


device.start()
last = said = ticks_ms()
waiting_longest = any_longest = n = 0
least = gc.mem_free()
while True:
    waiting, t = device.phase == "waiting", ticks_ms()
    device.loop()
    took = ticks_diff(ticks_ms(), t)
    any_longest = max(any_longest, took)
    if waiting and device.phase == "waiting":
        waiting_longest = max(waiting_longest, took)
    if n < 5 and ticks_diff(t, last) > 200:
        last = t
        device.send("room", {"n": n})
        n += 1
    if ticks_diff(t, said) > 5000:
        said = t
        gc.collect()
        print("STATS waiting=%d any=%d free=%d" % (waiting_longest, any_longest, gc.mem_free()), system())
        waiting_longest = any_longest = 0
    sleep_ms(2)
