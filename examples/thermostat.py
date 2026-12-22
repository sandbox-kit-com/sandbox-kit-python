"""A program that works with a device: turns its LED on while it is warm in the room.

    SANDBOX_KIT_KEY=<API key with read and control> python examples/thermostat.py https://iot.sandbox-kit.com/v1/w/<ID> <device>
"""
import os
import sys

from sandbox_kit.iot_app import App

url, device = sys.argv[1:3]
app = App(url, key=os.environ["SANDBOX_KIT_KEY"])
app.on_error(print)
print("beep:", app.command(device, "beep").finished().status)
asked = None


@app.on_record("room")
def room(record):
    global asked
    temperature = record and record["values"].get("temperature")
    if temperature is None:
        return
    # On from 23 degrees, off below 22: with one limit it would flicker around it.
    led = "on" if temperature >= 23 else "off" if temperature < 22 else asked
    print(temperature, led)
    if led != asked:
        app.set_desired(device, {"led": led})
        asked = led


@app.on_state(device)
def state(s):
    print("the device says", s["reported"])


app.run_forever()
