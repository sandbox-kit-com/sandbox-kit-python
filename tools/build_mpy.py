"""Compiles the library for MicroPython into mpy/ (python tools/build_mpy.py; --check: is it up to date?).
On a board, compiling the sources makes MicroPython take memory that https:// needs."""
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILES = ("__init__", "platform", "http", "iot", "iot_app", "iot_files", "iot_ota", "iot_key", "iot_certificate", "iot_gateway", "ed25519")


def build(folder):
    os.makedirs(folder, exist_ok=True)
    for name in FILES:
        subprocess.run([sys.executable, "-m", "mpy_cross", "-s", "sandbox_kit/%s.py" % name, "-o", os.path.join(folder, name + ".mpy"),
                        os.path.join(ROOT, "src/sandbox_kit", name + ".py")], check=True)


def outdated():
    with tempfile.TemporaryDirectory() as t:
        build(t)
        return [n for n in FILES if _read(os.path.join(t, n + ".mpy")) != _read(os.path.join(ROOT, "mpy/sandbox_kit", n + ".mpy"))]


def _read(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


if __name__ == "__main__":
    if "--check" in sys.argv:
        old = outdated()
        print("out of date: " + ", ".join(old) if old else "up to date")
        sys.exit(bool(old))
    build(os.path.join(ROOT, "mpy/sandbox_kit"))
    with open(os.path.join(ROOT, "package.json")) as f:
        version = json.load(f)["version"]
    with open(os.path.join(ROOT, "mpy/package.json"), "w") as f:
        json.dump({"urls": [["sandbox_kit/%s.mpy" % n, "sandbox_kit/%s.mpy" % n] for n in FILES], "version": version}, f, indent=2)
        f.write("\n")
