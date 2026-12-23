# Stays on the device as it is. It starts app.py, or the newer one that came, and goes back when that does
# not work. Python on a PC: python main.py. A board: copy main.py and app.py to it.
from sandbox_kit import iot_ota

iot_ota.run("app")
