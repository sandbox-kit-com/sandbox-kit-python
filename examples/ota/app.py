"""The program that is replaced over the network.

1. Fill in URL and PUBLIC_KEY (on the Deployments screen), and start main.py.
2. Raise VERSION, change something you can see, and add this file on the Deployments screen: the same
   version, and as hardware the model shown under Devices (for a PC: any). Deploy it to this device.
3. Then deploy one that cannot work (raise an error at the top) and see the older one come back.

What you deploy is a file on a server: no password in it. A board joins the Wi-Fi in main.py, before run().
"""
import time

from sandbox_kit.iot import Device
from sandbox_kit.iot_ota import Ota

VERSION = "1.0.0"  # raise it every time
URL = "https://iot.sandbox-kit.com/v1/w/<ID>"
PUBLIC_KEY = "<the public key on the Deployments screen>"

print("This is", VERSION)
device = Device(URL, hardware_id="my-updated-one", firmware_version=VERSION)
ota = Ota(device, PUBLIC_KEY, on_progress=lambda done, total: print("%d %%" % (done * 100 // total)))
device.on_hello(lambda name: print("I am", name))
device.on_error(print)

device.start()
last = 0
while True:
    device.loop()  # does the updates too
    if time.time() - last >= 10:
        last = time.time()
        device.send("room", {"uptime": int(time.time())})
    time.sleep(0.01)
