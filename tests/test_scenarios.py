import json

import pytest
import scenario_runner

with open(scenario_runner.here + "/scenarios/iot.json") as f:
    FILE = json.load(f)


@pytest.mark.parametrize("scenario", FILE["scenarios"], ids=lambda s: s["name"])
def test_scenario(scenario):
    scenario_runner.play(FILE, scenario)
