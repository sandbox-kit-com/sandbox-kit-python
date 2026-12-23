# main.py of the board in test_board.py: as in examples/ota, with the Wi-Fi.
import join
from sandbox_kit import iot_ota

print("SYSTEM", join.system())
iot_ota.run("app", trial_ms=60000)
