"""Does the lamp do what it is asked to? Run: pytest examples/device_test"""


def test_led_turns_on(app, device, lamp_off):
    app.set_desired(device, {"led": "on"})
    app.wait_state(device, {"led": "on"})  # what the device reports, not what was asked for


def test_led_turns_off_again(app, device, lamp_off):
    app.set_desired(device, {"led": "on"})
    app.wait_state(device, {"led": "on"})
    app.set_desired(device, {"led": "off"})
    app.wait_state(device, {"led": "off"})
