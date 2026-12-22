"""Test Lab: same engine, every input settable, never a real command."""

import ast
import json
import pathlib

import pytest

from custom_components.ha_smart_charging.core import engine as core_engine
from custom_components.ha_smart_charging_test_lab import simulation as lab
from custom_components.ha_smart_charging_test_lab.scenarios import SCENARIOS

LAB = pathlib.Path("custom_components/ha_smart_charging_test_lab")


async def make(key: str = "sunny") -> lab.Simulation:
    sim = lab.Simulation()
    await sim.perform("load_scenario", {"key": key})
    return sim


def journal(sim):
    return sim.engine.pipeline.journal


def test_same_engine_is_used():
    assert lab.Engine is core_engine.Engine and lab.run_cycle is core_engine.run_cycle


def test_no_way_to_hardware():
    """No product adapter, no service call, no state access in the sources."""
    for path in LAB.glob("*.py"):
        source = path.read_text("utf-8")
        assert "async_call" not in source and "hass.states" not in source, path
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert "adapters" not in node.module, path
                if node.module.startswith("custom_components.ha_smart_charging"):
                    assert ".core" in node.module, path


@pytest.mark.parametrize("key", list(SCENARIOS))
async def test_scenarios_only_would_send(key):
    sim = await make(key)
    await sim.perform("step", {"steps": 500, "step_s": 60})
    allowed = {"would_send", "suppressed", "failed"}
    assert {r.status.value for r in journal(sim)} <= allowed
    json.dumps(sim.view())
    json.dumps(await sim.perform("export_log", {}))


async def test_sunny_charges_and_deadline_reaches_target():
    sim = await make()
    await sim.perform("step", {"steps": 480, "step_s": 60})
    assert sim.inputs["soc"] > 60
    sim = await make("deadline")
    await sim.perform("step", {"steps": 658, "step_s": 60})
    assert sim.inputs["soc"] == pytest.approx(80, abs=0.6)


async def test_phase_scenarios():
    sim = await make("phase_switch")
    await sim.perform("step", {"steps": 1000, "step_s": 20})
    assert "phase_request" in {r.type.value for r in journal(sim)}
    sim = await make("contactor_stuck")
    await sim.perform("step", {"steps": 30, "step_s": 10})
    assert sim.engine.fsm.fault == "contactor_stuck"
    await sim.perform("restart", {})
    assert sim.engine.fsm.locked


@pytest.mark.parametrize("key", list(lab.INPUTS))
async def test_every_input_is_settable(key):
    sim = await make()
    spec = lab.INPUTS[key]
    values = spec.choices or (
        (True, False) if isinstance(spec.default, bool) else (spec.min, spec.max))
    await sim.perform("set_inputs", {"closed_loop": False, "follow_profile": False})
    for value in values:
        await sim.perform("set_inputs", {key: value})
        if key not in ("closed_loop", "follow_profile", "enabled", "set_current_a",
                       "contactor_target", "contactor_feedback"):
            assert sim.inputs[key] == value
    with pytest.raises(lab.SimulationError):
        await sim.perform("set_inputs", {key: "switch.real_wallbox"})


@pytest.mark.parametrize("kind", lab.FAULTS)
@pytest.mark.parametrize("key", lab.READINGS)
async def test_every_reading_can_fail(key, kind):
    sim = await make()
    await sim.perform("set_mode", {"mode": "smart"})
    await sim.perform("set_fault", {"key": key, "kind": kind, "age_s": 200000})
    await sim.perform("step", {"steps": 40, "step_s": 30})
    assert key in sim.view()["faults"]
    if key in ("enabled", "set_current_a", "charger_state") and kind != "stale":
        assert sim.engine.decision.enable is None


async def test_ack_modes():
    for mode, result in (("timeout", "ack_timeout"), ("offline", "offline"),
                         ("ok", "acknowledged")):
        sim = await make()
        await sim.perform("set_inputs", {"ack_mode": mode})
        await sim.perform("set_mode", {"mode": "fast"})
        await sim.perform("step", {"steps": 6, "step_s": 10})
        first = journal(sim)[0]
        assert first.simulated_result == result or first.error == result
        assert first.status.value != "acknowledged"


async def test_step_back_is_exact():
    sim = await make("deadline")
    await sim.perform("step", {"steps": 5})
    before = json.dumps(sim.view()["decision"]), dict(sim.inputs), sim.now
    await sim.perform("step", {"steps": 300, "step_s": 60})
    await sim.perform("step_back", {})
    assert (json.dumps(sim.view()["decision"]), sim.inputs, sim.now) == before


async def test_identical_inputs_give_identical_commands():
    runs = []
    for _ in range(2):
        sim = await make("cloudy")
        await sim.perform("step", {"steps": 300, "step_s": 60})
        runs.append([(r.ts, r.type, r.value, r.reason) for r in journal(sim)])
    assert runs[0] == runs[1] and runs[0]


async def test_limit_and_continuous_actions():
    sim = await make()
    await sim.perform("set_limit", {"limit_soc": 70})
    await sim.perform("set_continuous", {"value": "once"})
    view = sim.view()
    assert view["soc_limit"] == 70 and view["continuous"] == "once"
    for action, data in (("set_limit", {"limit_soc": 5}), ("set_continuous", {})):
        with pytest.raises(lab.SimulationError):
            await sim.perform(action, data)


async def test_time_and_forecast_changes():
    sim = await make()
    await sim.perform("step", {"steps": 60})
    await sim.perform("set_time", {"time": "2026-06-14T03:00:00"})
    assert sim.view()["now"] == "2026-06-14T01:00:00+00:00"
    await sim.perform("step", {"steps": 5})
    await sim.perform("set_forecast", {"mode": "series", "points": [
        {"start": f"2026-06-14T{h:02}:00:00", "pv_w": 5000} for h in range(4, 9)]})
    assert sim.engine.forecast_ok and not sim.engine.load_ok
    await sim.perform("set_inputs", {"forecast_age_h": 10})
    assert sim.engine.forecast_problem == "forecast_stale"
    with pytest.raises(lab.SimulationError):
        await sim.perform("set_forecast", {"mode": "profile", "pv": [1, 2]})


async def test_scenario_roundtrip_and_bad_import():
    sim = await make("guest")
    await sim.perform("save_scenario", {"name": "Mein Test"})
    exported = json.loads(json.dumps(await sim.perform("export_scenario", {})))
    other = lab.Simulation()
    await other.perform("import_scenario", {"scenario": exported})
    assert other.engine.guest.target_kwh == 12 and other.now == sim.now
    for broken in ({}, {"start": "x"}, {**exported, "inputs": {"soc": 500}},
                   {**exported, "vehicles": [{}]}):
        with pytest.raises(lab.SimulationError):
            await other.perform("import_scenario", {"scenario": broken})
    assert other.engine.guest.target_kwh == 12
