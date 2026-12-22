# On the board: joins the network. Settings are in test.json (test_board.py).
import json
from time import sleep_ms

import esp32
import network

with open("test.json") as f:
    settings = json.load(f)
wlan = network.WLAN(network.STA_IF)
wlan.active(True)
while not wlan.isconnected():
    try:
        wlan.connect(settings["ssid"], settings["password"])
    except OSError:
        pass
    for _ in range(100):
        if wlan.isconnected():
            break
        sleep_ms(100)
    else:
        wlan.disconnect()


def system():
    """Memory outside of MicroPython's own, which TLS uses: free, and the largest piece."""
    info = esp32.idf_heap_info(esp32.HEAP_DATA)
    return "system=%d largest=%d" % (sum(i[1] for i in info), max(i[2] for i in info))
