"""What is given out is made from what is tested."""
import json
import os
import sys

import pytest
from sandbox_kit import __version__

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_versions():
    for name in ("package.json", "mpy/package.json"):
        with open(os.path.join(ROOT, name)) as f:
            assert json.load(f)["version"] == __version__, name


def test_mpy():
    pytest.importorskip("mpy_cross")
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import build_mpy
    assert build_mpy.outdated() == [], "run: uv run python tools/build_mpy.py"
