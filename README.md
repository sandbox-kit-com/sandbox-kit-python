# sandbox-kit (Python, MicroPython)

[日本語](README.ja.md)

Client library for [Sandbox Kit](https://sandbox-kit.com/): a place to try and learn cloud services, free and with no sign-up. The same code runs on Python (3.9 or later) and on MicroPython. No dependencies.

Now in it, for [IoT Sandbox Kit](https://iot.sandbox-kit.com/): **`sandbox_kit.iot`**, a device, and **`sandbox_kit.iot_app`**, a program that works with devices. The device follows the same rules as the JavaScript and Arduino libraries, and all of them pass the same tests.

> Version 0.x: names may still change. Sandbox Kit promises nothing about storage or availability; do not use it for work.
>
> Send only what anybody may see. No real names, addresses or contact details, and no photos you took (they may carry the place they were taken): use made-up data. See [what to put in, and what not](https://sandbox-kit.com/guide/#data).

## Try it

1. Create a workspace at [iot.sandbox-kit.com](https://iot.sandbox-kit.com/), and a channel `room`.
2. `pip install sandbox-kit`
3. Run this with your workspace's ID:

```python
import random, time
from sandbox_kit.iot import Device

device = Device("https://iot.sandbox-kit.com/v1/w/<ID>", hardware_id="my-first-lamp", store="token.txt")

@device.on_desired                      # the state asked for on the screen
def desired(state):
    print("LED", state.get("led"))
    device.report({"led": state.get("led")})   # tell what it became

@device.on_command("beep")              # what it returns is the command's result
def beep(args):
    return {"beeped": True}

device.on_error(print)
device.start()
last = 0
while True:
    device.loop()                       # call it often; it returns at once, also while it waits
    if time.time() - last >= 10:
        last = time.time()
        device.send("room", {"temperature": 20 + random.random() * 5})
    time.sleep(0.01)
```

## Working with devices

An `App` reads, gives instructions, and is told of changes. Most of it needs an API key (Access on the management screen). Do not write the key into a file that goes to a repository.

```python
from sandbox_kit.iot_app import App

app = App("https://iot.sandbox-kit.com/v1/w/<ID>", key="<API key>")
print(app.latest("room"))
app.set_desired("my-lamp", {"led": "on"})
print(app.command("my-lamp", "beep").finished().result)   # waits for the device

@app.on_record("room")                                    # now, and each time one arrives
def room(record):
    print(record["values"])

app.run_forever()
```

Reading and operating return when they are answered. With a loop of your own, call `app.loop()` often instead of `run_forever()`. More in `examples/`.

On a board an `App` uses one connection, as two do not fit in the memory with `https://`: each request of yours ends the wait, which then goes on where it was. With `https://` that takes about 3 seconds of connecting, during which your loop stands still.

## Replacing the program from afar (OTA)

A program that is one file is replaced from the Deployments screen, on a PC and on a board with MicroPython alike.

```python
# main.py: stays on the device as it is
from sandbox_kit import iot_ota
iot_ota.run("app")                  # runs app.py, or the newer one that came
```

```python
# app.py: this is what you deploy
from sandbox_kit.iot import Device
from sandbox_kit.iot_ota import Ota

device = Device("https://iot.sandbox-kit.com/v1/w/<ID>", hardware_id="my-lamp", firmware_version="1.0.0")
ota = Ota(device, "<the public key on the Deployments screen>")
device.run_forever()
```

The signature is checked, then the file is downloaded beside the running one and started on trial. When it reaches the server it is kept, and `done` is reported. When it fails, ends, or does not reach the server in 3 minutes, the one before comes back and reports `failed` and why; that deployment is not tried again.

- Raise the version every time. `firmware_version` in the program and the version on the screen are the same.
- No password in the file you deploy. A board joins the Wi-Fi in `main.py`.
- `on_start(version)` returning `False` means not now (the battery is low, someone is using it). It is asked again at the next sync.
- A device that sleeps calls `loop()` until `ota.busy` is `False`, then sleeps.
- Only `app.py` is replaced: not MicroPython itself, the library or `main.py`.

See `examples/ota/`, and the guide [OTA](https://iot.sandbox-kit.com/docs/ota.html).

## Files

What is larger than a value, such as a finely measured waveform or a picture for a screen. Import `iot_files` only when you use it.

```python
from sandbox_kit.iot_files import Files

files = Files(device)                          # with the device's temporary token: no API key
files.put("pump1/latest.csv", data)             # bytes or str; the same name again makes a new version
menu = files.get("signage/menu.png")           # bytes
```

`Files(app)` uses the API key of an `App`. Every call returns when it is answered, and `loop()` stands still meanwhile. On a board without room for all of it, give `put` a file opened with `"rb"`, and read with `files.get(name, write=f.write)`: both go in pieces. An ESP32 without PSRAM needs this for `https://` (with 30 KB in its memory it could not connect). Up to 256 KB a file, 20 MB and 500 files in all. The ideas are in the guide [Sending large data, showing pictures](https://iot.sandbox-kit.com/docs/files.html).

## Gateways

A device can carry what others say that cannot reach the server themselves, such as BLE or LoRa sensors. Import `iot_gateway` only when you use it.

```python
from sandbox_kit.iot_gateway import Gateway

gateway = Gateway(device)

def heard(address, celsius):                   # call it from your radio code
    gateway.child(address, hardware="ble-thermo").send("cold", {"temperature": celsius})
```

Each child is a device of its own on the server. `child()` always gives the same object for the same ID, with the `send` `report` `event` `log` `on_desired` `on_config` `on_command` of a `Device`. Values carry the time they were heard. Call `heard()` when a child is there with nothing to send. A child not heard for a minute is left out, so one that stopped goes offline on the server too. First set the communication of the gateway's profile to "gateway" on the management screen. The ideas are in the guide [Gateways](https://iot.sandbox-kit.com/docs/gateway.html).

## A key instead of a token

A device token is usually enough. With a key, nothing secret is ever sent: the device signs its hello, and the server has only the public key. Import `iot_key` only when you use it.

```python
from sandbox_kit.iot import Device
from sandbox_kit.iot_key import Key

device = Device("https://iot.sandbox-kit.com/v1/w/<ID>", hardware_id="my-lamp", key=Key("lamp.pem"))
```

The private key is made at the first hello and stays in that file (PEM, P-256; a key made elsewhere works too). The first hello brings the public key to the server. Once you add authentication on the management screen (or give `provisioning_token`), only who has the key is this device. If the file is lost, "Hand over again" on the screen brings the device back. Keep it out of your repository. Whoever holds a board can read the files on it. On an ESP32 without PSRAM a signature takes about 0.7 s, and `loop()` stands still meanwhile (only for a hello; about 2 s for the first one after a start).

With `CertifiedKey` the device shows a certificate of the same key: what an authority says about the key, good for a limited time. Once authenticated, it asks the authority of the workspace for one (good for a year), keeps it in the second file, and gets the next after two thirds of the time. When the certificate has ended or is revoked, the device says hello with its key as before and gets another; to shut a device out, revoke its key too.

```python
from sandbox_kit.iot_certificate import CertifiedKey

device = Device("https://iot.sandbox-kit.com/v1/w/<ID>", hardware_id="my-lamp", key=CertifiedKey("lamp.pem", "lamp.crt"))
```

## Testing real devices

An `App` can be the hands and eyes of a test: ask, then wait until the device says it is so.

```python
def test_led_turns_on():
    app.set_desired("my-lamp", {"led": "on"})
    app.wait_state("my-lamp", {"led": "on"})     # raises Error when it is not so in 70 s
```

`examples/device_test/` runs against a virtual device or any other. For a set that also writes the sketch to an ESP32, see `examples/DeviceTest` of the Arduino library, and the guide [Testing real hardware](https://iot.sandbox-kit.com/docs/test.html).

## What it does for you

Saying hello and again when the temporary token ends; the pace the server asks for; waiting for instructions without holding up your loop; sending again after a lost answer without doubling a record or running a command twice; the measured time of each record in the server's clock; keeping the device token.

Connecting blocks for a moment (longer for `https://` on a board).

## Boards

What differs from board to board is in `platform.py`, not in your program. On MicroPython the hardware ID and the model are known, and the device token is kept in NVS on ESP32 and in a file elsewhere. The library is installed from GitHub:

```
mpremote mip install github:sandbox-kit-com/sandbox-kit-python/mpy     # MicroPython 1.29, compiled: for https:// on boards without PSRAM
mpremote mip install github:sandbox-kit-com/sandbox-kit-python         # the sources: any version
```

The compiled one matters: compiling the sources on an ESP32 without PSRAM makes MicroPython take the memory that TLS needs, and `https://` fails with `ENOMEM`.

For `https://` on a board give `ca=` (the server's CA certificate, on the management screen) or `verify=False`; `http://` is lighter and fine for values that are no secret. The clock of the board, which checking a certificate needs, is set from the server first. Tried on an ESP32 with MicroPython 1.29.

## Main names

`Device(url, hardware_id, hardware, firmware_version, info, device_token, provisioning_token, store, wait, batch_ms, max_records, ca, verify, key)` · `start` `loop` `stop` `run_forever` `flush` · `send` `report` `event` `log` `info` `result` `firmware_status` `active` · `on_desired` `on_config` `on_command` `on_firmware` `on_hello` `on_device_token` `on_error` `on_dropped`

`Ota(device, public_key, on_start, on_progress, on_restart)` · `on_trial` `busy` · `iot_ota.run(name, folder, trial_ms)`

`App(url, key, ca, verify, timeout_ms, one_connection)` · `latest` `records` `all_records` `rollups` `state` `variable` · `send` `set_desired` `set_variable` `command` `command_all` `get_command` · `on_record` `on_state` `on_variable` `on_error` `forget` · `wait_state` `wait_record` · `loop` `run_forever` `close`

`Gateway(device, max_records)` · `child(hardware_id, hardware)` `forget` `children`

`Key(path)` · `public_key` `fingerprint` `sign`

`CertifiedKey(path, certificate)` · `expires`, and all of `Key`

`Files(device or app)` · `put(name, data, type, meta)` `get(name, version, write)` `info` `list(prefix, limit, cursor)` `delete`

## Tests

`uv run pytest`. `tests/scenarios/iot.json` says step by step what a device must do; every client library of Sandbox Kit plays the same file. It is copied from the server's repository, so propose changes in an issue.

MIT License
