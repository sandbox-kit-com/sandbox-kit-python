# Runs on the board (test_board.py): an app that works with a device elsewhere.
import gc
from time import sleep_ms, ticks_diff, ticks_ms

from join import settings, system
from sandbox_kit.iot_app import App

print("MEMORY", gc.mem_free(), system())
app = App(settings["url"], key=settings["key"], ca=settings.get("ca"))
device = settings["device"]
app.on_error(lambda e: print("ERROR", e, system()))
app.on_state(device, lambda s: print("STATE", s["reported"].get("led")))
app.on_record("room", lambda r: print("RECORD", r and r["values"]["n"]))


def go_on(ms):
    longest, start = 0, ticks_ms()
    while ticks_diff(ticks_ms(), start) < ms:
        t = ticks_ms()
        app.loop()
        longest = max(longest, ticks_diff(ticks_ms(), t))
        sleep_ms(2)
    gc.collect()
    print("STATS longest=%d free=%d" % (longest, gc.mem_free()), system())


go_on(8000)
app.set_desired(device, {"led": "on"})
print("ASKED")
c = app.command(device, "beep", {"ms": 100}).finished()
print("RESULT", c.status, c.result["beeped"])
go_on(5000)
print("END")
while True:
    app.loop()
    sleep_ms(2)
