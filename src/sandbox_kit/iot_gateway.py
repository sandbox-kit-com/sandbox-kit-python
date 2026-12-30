"""IoT Sandbox Kit: a device that carries what others say, such as BLE or LoRa sensors that cannot reach the server.

    from sandbox_kit.iot import Device
    from sandbox_kit.iot_gateway import Gateway

    device = Device("https://iot.sandbox-kit.com/v1/w/<ID>", hardware_id="my-gateway")
    gateway = Gateway(device)

    def heard(address, celsius):             # call it from your radio code
        gateway.child(address, hardware="ble-thermo").send("cold", {"temperature": celsius})

The profile of the device has to be a gateway (its communication, on the screen). Each child is a device of its own
there, and says nothing by itself: it is online for as long as you hear it.
"""

from . import platform
from .http import Error
from .iot import Thing

_HERE_MS = 60000


class Child(Thing):
    """One device behind the gateway. Like a Device: send, report, event, log, on_desired, on_config, on_command."""

    def __init__(self, now, max_records, hardware_id, hardware):
        Thing.__init__(self, now, max_records)
        self.hardware_id = hardware_id
        self.hardware = hardware
        self.name = None  #: Given by the server.
        self._heard, self._news = now(), True  # news: heard since it was named to the server

    def heard(self):
        """The child is there, with nothing to send. Instructions for it come for a minute after it was heard."""
        self._heard, self._news = self._now(), True

    def send(self, channel, record):
        """Sends a record (a dict) to a channel. Returns at once. Its time is now: when it was heard."""
        self.heard()
        Thing.send(self, channel, record)

    def report(self, state):
        self.heard()
        Thing.report(self, state)

    def on_error(self, f):
        """f(error): the server did not take what this child said."""
        return self._on("error", f)


class Gateway:
    def __init__(self, device, max_records=None):
        """max_records: how many each child keeps while there is no connection."""
        self.children = {}
        self._device = device
        self._most = max_records or (20 if platform.MICRO else 1000)
        device._gateway = self

    def child(self, hardware_id, hardware=None):
        """The child with this hardware ID, for example the address of its radio. Always the same object."""
        child = self.children.get(hardware_id)
        if not child:
            child = self.children[hardware_id] = Child(self._device._now, self._most, hardware_id, hardware)
        return child

    def forget(self, hardware_id):
        """Stops carrying it. It stays on the server."""
        self.children.pop(hardware_id, None)

    def _queued(self):
        for c in self.children.values():
            if c._queued():
                return True
        return False

    def _fill(self, body, most):
        """Puts the children into a request; most: how many lines may go up, 0 for only asking what waits for them."""
        now, count, children = self._device._now(), 0, {}
        for hardware_id, c in self.children.items():
            up = most > count and c._queued()
            if not up and not c._news and now - c._heard > _HERE_MS:
                continue  # to name it would keep it online
            c._news = False
            child = children[hardware_id] = {}
            if up:
                count += c._fill(child, most - count, self._device._offset)
            if c.hardware:
                child["hardware"] = c.hardware
            if c._have:
                child["have"] = dict(c._have)
        if children:
            body["children"] = children
        return count

    def _answered(self, children):
        for hardware_id, j in children.items():
            c = self.children.get(hardware_id)
            if not c:
                continue
            if "error" in j:
                c._tell("error", Error(0, j["error"], j.get("message", "")))
            else:
                c.name = j["device"]
                c._down(j)
