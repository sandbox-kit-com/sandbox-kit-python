"""What every test uses. Which device is tested comes from outside, so the same tests run against a
virtual device, examples/lamp.py and a real board:

    IOT_URL      https://iot.sandbox-kit.com/v1/w/<ID>
    IOT_KEY      an API key with read and control
    IOT_DEVICE   the name of the device
"""
import os

import pytest
from sandbox_kit.iot_app import App


def setting(name):
    value = os.environ.get(name)
    if not value:
        pytest.exit("%s is not set (see conftest.py)" % name, returncode=2)
    return value


@pytest.fixture(scope="session")
def app():
    app = App(setting("IOT_URL"), key=setting("IOT_KEY"))
    yield app
    app.close()


@pytest.fixture(scope="session")
def device():
    return setting("IOT_DEVICE")


@pytest.fixture
def lamp_off(app, device):
    """Every test starts from the same state, whatever the one before left."""
    app.set_desired(device, {"led": "off"})
    app.wait_state(device, {"led": "off"})
