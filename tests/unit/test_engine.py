"""Closed-loop behaviour of the engine."""

import json
from datetime import timedelta

import pytest

from custom_components.ha_smart_charging.core.engine import Engine, EngineError
from custom_components.ha_smart_charging.core.models import (
    ChargePlan,
    CommandStatus,
    Mode,
    Reading,
    Release,
    VehicleProfile,
)
from custom_components.ha_smart_charging.core.phase_fsm import PhaseState

from .plant import T0, Plant


def add_plan(p: Plant, hours: float, target: float, **kw) -> None:
    when = T0 + timedelta(hours=hours)
    p.eng.save_plan(ChargePlan("plan", "car", when.strftime("%H:%M"), target,
                               date=when.date().isoformat(), **kw), p.now)


async def test_pv_start_delay_current_and_stop():
    p = Plant(smoothing_s=0)
    p.pv = 6000
    await p.run(110)
    assert not p.enabled and p.d.reason == "pv_wait_start"
    await p.run(60)
    # 6000 - 300 - 200 = 5500 W -> 7 A on three phases
    assert p.enabled and p.amps == 7 and p.d.reason == "pv_charging"
    assert p.types() == ["set_current", "enable"]
    p.pv = 1000
    await p.run(60)
    assert p.enabled and p.amps == 6 and p.d.reason == "pv_hold"
    await p.run(180)
    assert not p.enabled and p.d.reason == "pv_insufficient"


async def test_no_command_flood():
    p = Plant()
    p.pv = 8000
    await p.run(3600)
    assert len(p.sent) <= 4
    assert all(r.status is CommandStatus.ACKNOWLEDGED for r in p.eng.pipeline.journal)


async def test_cloud_flicker_does_not_toggle():
    p = Plant()
    for n in range(60):
        p.pv = 7000 if n % 2 else 3000
        await p.run(30)
    assert p.types().count("disable") <= 1


@pytest.mark.parametrize(
    ("share", "pv", "charges"),
    [(100, 4000, False), (75, 4000, True), (50, 2700, True), (50, 2300, False),
     (0, 0, True)],
)
async def test_pv_share(share, pv, charges):
    p = Plant(pv_share_pct=share)
    p.pv = pv
    await p.run(600)
    assert p.enabled is charges
    if charges:
        assert p.d.allowed_grid_w > 0 and p.d.reason == "pv_bridge"


async def test_no_forced_grid_charging_without_plan():
    p = Plant()
    await p.run(3600)
    assert not p.sent


async def test_off_and_fast():
    p = Plant()
    p.eng.set_mode(Mode.FAST)
    await p.run(60)
    assert p.enabled and p.amps == 16
    p.eng.set_mode(Mode.OFF)
    await p.run(20)
    assert not p.enabled


async def test_stale_grid_stops_pv_after_delay():
    p = Plant()
    p.pv = 8000
    await p.run(300)
    assert p.enabled
    p.override["grid_w"] = Reading.ok(-5000, p.now)
    await p.run(90 + 60)
    assert p.enabled and p.d.reason == "grid_data_missing"
    await p.run(240)
    assert not p.enabled


@pytest.mark.parametrize("error", ["unknown", "unavailable"])
async def test_unavailable_charger_gets_no_commands(error):
    p = Plant()
    p.eng.set_mode(Mode.FAST)
    p.override["set_current_a"] = Reading(None, p.now, error)
    await p.run(60)
    assert not p.sent and p.d.enable is None


async def test_grid_limit():
    p = Plant(grid_limit_w=8000)
    p.eng.set_mode(Mode.FAST)
    await p.run(120)
    assert p.amps == 11 and p.d.limit == "grid"  # (8000 - 300) / 690
    p.override["grid_w"] = Reading(None, None, "unavailable")
    await p.run(20)
    assert not p.enabled


# -- plan ---------------------------------------------------------------------


async def test_plan_reaches_target_with_rare_changes():
    p = Plant()
    add_plan(p, 6, 80)  # 20 kWh AC
    await p.run(60)
    assert not p.enabled and p.d.next_action.code == "grid_start"
    await p.run(6 * 3600 - 660)
    assert p.soc == pytest.approx(80, abs=0.6)
    currents = [r.value for r in p.sent if r.type == "set_current"]
    assert currents[0] == 15 and len(currents) <= 4


async def test_slow_vehicle_uses_16a():
    p = Plant()
    p.car_efficiency = 0.93  # nine minutes late at 15 A
    add_plan(p, 4, 80)
    await p.run(4 * 3600 - 120)
    assert 16 in [r.value for r in p.sent if r.type == "set_current"]
    assert p.soc == pytest.approx(80, abs=0.6)


async def test_forecast_changes_the_decision():
    """Same measurements, different forecast: the grid start must move."""
    sunny, dark = Plant(), Plant()
    for p in (sunny, dark):
        p.house = 0
        add_plan(p, 6, 80)
    sunny.eng.pv_forecast = sunny.forecast({h: 9000 if 1 <= h < 4 else 0
                                            for h in range(8)})
    await sunny.run(3 * 3600 + 1800)
    await dark.run(3 * 3600 + 1800)
    # the sun did not show up, but until now the plan had relied on it
    assert sunny.d.plan.forecast_used and not dark.d.plan.forecast_used
    assert sunny.d.plan.pv_kwh > 0 and dark.d.plan.pv_kwh == 0
    assert sunny.d.plan.grid_start >= dark.d.plan.grid_start


async def test_missing_soc_blocks_plan_only():
    p = Plant()
    p.soc = None
    add_plan(p, 1, 80)
    await p.run(300)
    assert p.d.plan.status == "no_soc" and not p.enabled
    p.pv = 9000
    await p.run(300)
    assert p.enabled


async def test_auto_share_needs_forecast():
    p = Plant(auto_pv_share=True, pv_share_pct=80)
    await p.run(20)
    assert (p.d.pv_share_source, p.d.pv_share_pct) == ("manual", 80)
    p.eng.pv_forecast = p.forecast({h: 4500 for h in range(20)})
    await p.run(20)
    assert p.d.pv_share_source == "auto" and 50 <= p.d.pv_share_pct < 100


async def test_vehicle_limit():
    p = Plant()
    p.eng.vehicles["car"].limit_soc = 52
    p.eng.set_mode(Mode.FAST)
    await p.run(1800)
    assert not p.enabled and p.d.reason == "limit_reached"
    assert p.soc == pytest.approx(52, abs=0.2)


async def test_one_off_plan_expires_recurring_stays():
    p = Plant()
    add_plan(p, 1, 40)
    await p.run(3700)
    assert p.eng.plans["plan"].enabled is False
    with pytest.raises(EngineError, match="deadline_in_past"):
        p.eng.save_plan(ChargePlan("x", "car", "08:00", 80, date="2026-06-14"), p.now)


# -- vehicles and guests ------------------------------------------------------


async def test_vehicle_change_aborts_plan():
    p = Plant()
    p.eng.save_vehicle(VehicleProfile("small", "Small", phases=1, max_current_a=10))
    add_plan(p, 1, 80)
    await p.run(120)
    assert p.enabled and p.d.reason.startswith("plan_grid")
    p.eng.select_vehicle("small")
    await p.run(20)
    assert not p.enabled and p.d.plan is None
    p.eng.set_mode(Mode.FAST)
    await p.run(60)
    assert p.amps == 10
    assert "plan" in p.eng.plans


async def test_guest_energy_target():
    p = Plant()
    p.kwh = 7.0  # counter already running
    await p.run(10)
    add_plan(p, 10, 80)
    p.eng.start_guest(p.now, name="Besuch", target_kwh=2.0)
    p.eng.set_mode(Mode.FAST)
    await p.run(1800)
    assert not p.enabled and p.d.reason == "guest_target_reached"
    assert p.eng.guest_kwh() == pytest.approx(2.0, abs=0.1)
    assert p.eng.planning_soc is None and p.d.plan is None
    p.plugged = False
    await p.run(20)
    assert p.eng.guest is None and p.eng.vehicle.id == "car"
    assert p.eng.plans["plan"].enabled


async def test_guest_plan_with_end_time():
    p = Plant()
    p.eng.start_guest(p.now, target_kwh=5, end_time=p.now + timedelta(hours=3))
    await p.run(60)
    assert p.d.plan.target_kwh == 5 and p.d.plan.target_soc is None
    assert not p.enabled
    await p.run(3 * 3600 - 120)
    assert p.eng.guest_kwh() == pytest.approx(5, abs=0.1)


async def test_guest_prepared_before_plugging_in():
    p = Plant()
    p.plugged = False
    await p.run(10)
    p.eng.start_guest(p.now)
    await p.run(30)
    assert p.eng.guest is not None


async def test_override_ends_and_replans():
    p = Plant()
    p.eng.start_override(p.now, p.now + timedelta(minutes=10), None)
    add_plan(p, 9, 80)
    await p.run(300)
    assert p.enabled and p.amps == 16
    assert "override_conflicts_plan" in p.d.warnings
    await p.run(330)
    assert not p.enabled and p.eng.override is None and p.eng.mode is Mode.SMART
    p.eng.set_mode(Mode.OFF)
    with pytest.raises(EngineError, match="mode_off"):
        p.eng.start_override(p.now, None, 5)


# -- commands -----------------------------------------------------------------


async def test_observation_mode_never_sends():
    p = Plant()
    p.release = Release()
    p.eng.set_mode(Mode.FAST)
    await p.run(600)
    assert not p.sent
    journal = p.eng.pipeline.journal
    assert [r.type.value for r in journal] == ["set_current", "enable"]
    assert all(r.status is CommandStatus.SUPPRESSED for r in journal)
    assert all(r.error == "observation_mode" for r in journal)


async def test_missing_confirmation_is_never_claimed():
    p = Plant()
    p.react = False
    p.eng.set_mode(Mode.FAST)
    await p.run(400)
    records = p.eng.pipeline.journal
    for kind in ("set_current", "enable"):
        assert [r.attempt for r in records if r.type == kind] == [1, 2, 3]
    assert all(r.status is CommandStatus.FAILED and r.error == "ack_timeout"
               for r in records)
    assert "adapter_fault" in p.d.warnings


async def test_offline_adapter_recovers():
    p = Plant()
    p.accept = False
    p.eng.set_mode(Mode.FAST)
    await p.run(20)
    assert p.eng.pipeline.journal[0].error == "offline"
    p.accept = True
    await p.run(90)
    assert p.enabled


async def test_foreign_control_is_detected():
    p = Plant(min_command_interval_s=5)
    p.eng.set_mode(Mode.FAST)
    await p.run(60)
    for _ in range(3):
        p.amps, p.amps_ts = 8, p.now
        await p.run(40)
    assert "external_conflict" in p.d.warnings


async def test_restart_keeps_state_but_not_open_confirmation():
    p = Plant()
    p.react = False
    p.eng.set_mode(Mode.FAST)
    add_plan(p, 5, 80)
    await p.run(10)
    data = json.loads(json.dumps(p.eng.dump()))
    eng = Engine("cp1")
    eng.load(data, p.now)
    assert eng.mode is Mode.FAST and eng.plans["plan"].target_soc == 80
    assert eng.pipeline.journal[0].status is CommandStatus.FAILED
    assert eng.pipeline.journal[0].error == "restart"
    assert eng.dump()["vehicles"] == data["vehicles"]
    json.dumps(eng.view(p.now))


async def test_restart_continues_running_session():
    p = Plant()
    p.pv = 8000
    await p.run(300)
    eng = Engine("cp1")
    eng.load(json.loads(json.dumps(p.eng.dump())), p.now)
    p.eng, count = eng, len(p.sent)
    await p.run(60)
    assert p.enabled and len(p.sent) == count


# -- phases -------------------------------------------------------------------


def phase_plant(**kw) -> Plant:
    p = Plant(**kw)
    p.contactor = True
    p.release = Release(True, "", True, "")
    return p


async def test_phase_down_and_up():
    p = phase_plant()
    p.pv = 3000  # not enough for 3P, plenty for 1P
    await p.run(290)
    assert p.phases == 3
    await p.run(600)
    assert p.phases == 1 and p.enabled and p.amps == 10
    order = [t for t in p.types() if t in ("phase_request", "enable")]
    assert order[0] == "phase_request"
    p.pv = 9000
    await p.run(500)
    assert p.phases == 1  # minimum time between changes
    await p.run(900)
    assert p.phases == 3 and p.enabled
    assert p.types().count("phase_request") == 2


async def test_switch_only_after_stop():
    p = phase_plant()
    p.eng.set_mode(Mode.FAST)
    await p.run(60)
    p.eng.settings.update({"phase_mode": "1"})
    await p.run(200)
    kinds = p.types()
    assert kinds[kinds.index("phase_request") - 1] == "disable"
    assert p.phases == 1 and p.enabled


async def test_not_released_phase_request_is_suppressed():
    p = Plant(phase_mode="1")
    p.eng.set_mode(Mode.FAST)
    await p.run(120)
    assert "phase_request" not in p.types()
    wish = [r for r in p.eng.pipeline.journal if r.type == "phase_request"]
    assert len(wish) == 1 and wish[0].error == "phase_evidence_missing"
    assert p.enabled  # current control stays usable with the fixed phases


async def fault(p: Plant, seconds: float = 200) -> str | None:
    p.eng.settings.update({"phase_mode": "1"})
    await p.run(seconds)
    return p.eng.fsm.fault


async def test_fault_stop_timeout():
    p = phase_plant()
    p.eng.set_mode(Mode.FAST)
    await p.run(60)
    p.react = False
    assert await fault(p) == "stop_timeout"
    assert "phase_request" not in p.types()


async def test_fault_zero_watt_is_not_enough():
    p = phase_plant()
    p.override["current_l1"] = Reading.ok(6.0, p.now + timedelta(seconds=60))
    assert await fault(p) == "stop_timeout"


async def test_fault_interlock_and_stuck_contactor():
    p = phase_plant()
    p.interlock = False
    assert await fault(p) == "interlock_missing"
    assert "phase_request" not in p.types()
    p = phase_plant()
    p.stuck = True
    assert await fault(p) == "contactor_stuck"


async def test_fault_wrong_voltage_and_ack():
    p = phase_plant()
    p.eng.settings.update({"phase_mode": "1"})
    while p.phases == 3:
        await p.run(10)
    p.override["voltage_l2"] = Reading.ok(230.0, p.now + timedelta(days=1))
    await p.run(120)
    assert p.eng.fsm.fault == "voltage_implausible"
    p.eng.set_mode(Mode.FAST)
    await p.run(60)
    assert not p.enabled and p.d.reason == "safety_lockout"
    with pytest.raises(EngineError, match="voltage_implausible"):
        p.eng.acknowledge_fault(p.now)
    p.override.clear()
    await p.run(10)
    p.eng.acknowledge_fault(p.now)
    await p.run(60)
    assert p.enabled


async def test_restart_during_switch_locks_persistently():
    p = phase_plant()
    p.eng.settings.update({"phase_mode": "1"})
    await p.run(20)
    assert p.eng.fsm.busy
    eng = Engine("cp1")
    eng.load(json.loads(json.dumps(p.eng.dump())), p.now)
    assert eng.fsm.state is PhaseState.FAULT_LOCKOUT
    assert eng.fsm.fault == "restart_during_switch"
    again = Engine("cp1")
    again.load(json.loads(json.dumps(eng.dump())), p.now)
    assert again.fsm.fault == "restart_during_switch"


async def test_unexpected_contactor_movement():
    p = phase_plant()
    await p.run(30)
    p.contactor, p.phases = False, 1
    await p.run(60)
    assert p.eng.fsm.fault == "contactor_unexpected"


async def test_contactor_moved_without_release_is_no_fault():
    p = phase_plant()
    await p.run(30)
    released, p.release = p.release, Release(True, "", False, "phase_evidence_missing")
    await p.run(20)
    p.contactor, p.phases = False, 1
    await p.run(20)
    p.release = released
    await p.run(90)
    assert p.eng.fsm.fault is None and p.eng.fsm.position == 1


def test_core_has_no_home_assistant_import():
    import pathlib
    core = pathlib.Path("custom_components/ha_smart_charging/core")
    for path in core.glob("*.py"):
        assert "import homeassistant" not in path.read_text("utf-8")
        assert "from homeassistant" not in path.read_text("utf-8")
