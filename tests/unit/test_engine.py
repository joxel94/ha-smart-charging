"""Closed-loop behaviour of the engine."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.ha_smart_charging.core.energy import EnergySplit
from custom_components.ha_smart_charging.core.engine import Engine, EngineError
from custom_components.ha_smart_charging.core.forecast import SurplusSlot
from custom_components.ha_smart_charging.core.limit_forecast import (
    LimitForecast,
    forecast_limit,
)
from custom_components.ha_smart_charging.core.models import (
    ChargePlan,
    CommandStatus,
    Mode,
    PlanResult,
    PlanStatus,
    Reading,
    Release,
    VehicleProfile,
)
from custom_components.ha_smart_charging.core.phase_fsm import (
    PhaseState,
    voltage_feedback,
)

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
     (5, 720, True), (5, 600, False), (0, 520, True), (0, 480, False), (0, 0, False)],
)
async def test_pv_share(share, pv, charges):
    p = Plant(pv_share_pct=share)
    p.pv = pv
    await p.run(600)
    assert p.enabled is charges
    if charges:
        assert p.d.allowed_grid_w > 0 and p.d.reason == "pv_bridge"


async def test_start_needs_lasting_surplus():
    """The measured value plus the expected change must last for half an hour."""
    p = Plant(pv_share_pct=0)
    p.pv = 1500
    p.eng.pv_forecast = p.forecast({0: 1500, 1: 1500, 2: 0, 3: 0, 4: 0})
    p.now = T0 + timedelta(minutes=115)
    p.eng.pv_forecast.issued = p.now
    await p.run(290)
    assert not p.enabled and p.d.reason == "pv_short"
    p = Plant(pv_share_pct=0)
    p.pv = 1500
    # a forecast that is too low but steady does not block real sunshine
    p.eng.pv_forecast = p.forecast(dict.fromkeys(range(6), 400))
    await p.run(300)
    assert p.enabled and p.d.reason == "pv_bridge"


async def test_continuous_once_and_always():
    p = Plant()
    p.eng.set_continuous("once")
    await p.run(60)
    assert p.enabled and p.amps == 6 and p.d.reason == "continuous"
    p.pv = 8000
    await p.run(400)
    assert p.amps == 10 and p.d.reason == "pv_charging"  # 7500 W / 690
    p.pv = 0
    await p.run(900)
    assert p.enabled and p.amps == 6
    assert p.types().count("disable") == 0
    p.plugged = False
    await p.run(20)
    p.plugged = True
    await p.run(300)
    assert not p.eng.continuous and not p.enabled
    p.eng.set_continuous("always")
    await p.run(60)
    stored = json.loads(json.dumps(p.eng.dump()))
    again = Engine("cp1")
    again.load(stored, p.now)
    assert p.enabled and again.continuous and not again.continuous_once
    p.eng.set_limit(10)
    await p.run(30)
    assert not p.enabled and p.d.reason == "limit_reached"
    p.eng.start_guest(p.now)
    with pytest.raises(EngineError, match="no_saved_vehicle"):
        p.eng.set_continuous("always")


async def test_flow_is_balanced():
    p = Plant()
    p.pv = 8000
    await p.run(600)
    f = p.eng.flow(p.now)
    assert f["pv_w"] + f["import_w"] == f["house_w"] + f["car_w"] + f["export_w"]
    assert (f["pv_w"], f["house_w"], f["car_w"]) == (8000, 300, p.power)
    p.override["pv_w"] = Reading(None, None, "unavailable")
    await p.run(10)
    assert p.eng.flow(p.now)["pv_w"] is None
    p.override["house_w"] = Reading.ok(300.0, p.now)
    await p.run(10)
    assert p.eng.flow(p.now)["pv_w"] == 8000


@pytest.mark.parametrize(("grid", "pv", "car", "expected"), [
    (514, 3, 9334, (3, 514, 0, 517, 0)),  # stopped, the charger reports it later
    (9800, 3, 9334, (3, 9800, 469, 9334, 0)),
    (-2000, 5000, 2500, (5000, 0, 500, 2500, 2000)),
    (-2000, 1500, 0, (2000, 0, 0, 0, 2000)),  # PV reading is late
    (400, -5, 0, (0, 400, 400, 0, 0)),
])
async def test_flow_shows_the_measured_sun(grid, pv, car, expected):
    p = Plant()
    p.override = {key: Reading.ok(float(value), p.now) for key, value in
                  (("grid_w", grid), ("pv_w", pv), ("power_w", car))}
    await p.run(10)
    f = p.eng.flow(p.now)
    assert tuple(f[k] for k in ("pv_w", "import_w", "house_w", "car_w", "export_w")) == (
        pytest.approx(expected))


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
    add_plan(p, 10, 80)
    await p.run(20)
    assert (p.d.pv_share_source, p.d.pv_share_pct) == ("manual", 80)
    p.eng.pv_forecast = p.forecast({h: 4500 for h in range(20)})
    await p.run(20)
    assert p.d.pv_share_source == "auto" and p.d.pv_share_pct < 100


@pytest.mark.parametrize("share", [0, 35, 100])
async def test_without_open_plan_the_share_of_the_user_counts(share):
    p = auto_plant({h: 2000 for h in range(24)}, hours=0, pv_share_pct=share)
    await p.run(20)
    chosen = ("manual", share)
    assert (p.d.pv_share_source, p.d.pv_share_pct) == chosen
    assert "auto_share" not in p.d.params
    add_plan(p, 10, 80)
    await p.run(20)
    assert (p.d.pv_share_source, p.d.pv_share_pct) == ("auto", 30)
    plan = next(iter(p.eng.plans.values()))
    p.eng.save_plan(replace(plan, enabled=False), p.now)
    await p.run(20)
    assert (p.d.pv_share_source, p.d.pv_share_pct) == chosen
    p.eng.save_plan(replace(plan, target_soc=p.soc - 5), p.now)
    await p.run(20)
    assert (p.d.pv_share_source, p.d.pv_share_pct) == chosen  # target reached


def auto_plant(hourly, target=80, hours=10, **settings):
    p = Plant(auto_pv_share=True, uncertainty_pct=0, **settings)
    p.eng.pv_forecast = p.forecast(hourly)
    if hours:
        add_plan(p, hours, target)
    return p


async def test_auto_share_full_when_the_sun_suffices():
    p = auto_plant({h: 9000 for h in range(24)}, target=60)
    await p.run(60)
    assert p.d.pv_share_pct == 100 and p.d.params["auto_share"]["enough"]
    assert p.d.plan.grid_kwh == pytest.approx(0, abs=0.05)


async def test_auto_share_drops_on_a_dull_day_with_plan():
    p = auto_plant({h: 2000 for h in range(24)})
    p.pv = 2000
    await p.run(600)
    info = p.d.params["auto_share"]
    assert p.d.pv_share_pct == 30 and p.enabled and not info["enough"]
    assert not info["window"] and p.d.plan.grid_start is None
    assert info["pv_kwh"] > info["full_pv_kwh"]


async def test_auto_share_waits_for_the_better_sun():
    """Weak sun now, strong sun later: starting now would only buy energy."""
    p = auto_plant({0: 1500, 4: 9000, 9: 0, 24: 0}, target=60)
    p.pv = 1500
    await p.run(600)
    assert p.d.pv_share_pct == 100 and not p.enabled


async def _grid_kwh(hourly, auto):
    # one value per hour, otherwise the forecast is a ramp between the points
    hourly = {h: hourly[max(k for k in hourly if k <= h)] for h in range(25)}
    p = auto_plant(hourly, target=75, hours=10)
    p.eng.settings.update({"auto_pv_share": auto})
    bought, shares = 0.0, []
    for step in range(10 * 60):
        p.pv = hourly[max(h for h in hourly if h * 60 <= step)]
        await p.run(60)
        bought += max(0.0, p.power - max(0.0, p.pv - p.house)) / 60000
        if not shares or shares[-1] != p.d.pv_share_pct:
            shares.append(p.d.pv_share_pct)
    assert p.soc >= 74.5
    return bought, shares


@pytest.mark.parametrize("hourly", [
    {0: 2500, 24: 2500}, {0: 1000, 3: 3500, 7: 1200, 24: 0}, {0: 1500, 4: 6000, 6: 1000},
])
async def test_auto_share_buys_less_energy(hourly):
    fixed, _ = await _grid_kwh(hourly, False)
    auto, shares = await _grid_kwh(hourly, True)
    assert auto < 0.75 * fixed
    assert len(shares) <= 5, shares  # no toggling


@pytest.mark.parametrize("target", [55, 62, 70, 90])
async def test_auto_share_is_the_highest_without_a_grid_window(target):
    p = auto_plant({h: [500, 1500, 2500, 3500, 4500, 3000, 1500, 0][min(h, 7)]
                    for h in range(24)}, target=target, hours=8)
    await p.run(20)
    plan, now = next(iter(p.eng.plans.values())), p.now - timedelta(seconds=10)
    windows = {}
    p.eng.settings.update({"auto_pv_share": False})
    for pct in range(0, 101, 10):
        p.eng.settings.update({"pv_share_pct": pct})
        await p.run(10)
        windows[pct] = p.eng.preview_plan(plan, now)["window_kwh"]
    p.eng.settings.update({"auto_pv_share": True})
    p.eng.controller.reset()
    await p.run(10)
    free = [pct for pct, kwh in windows.items() if kwh <= 0.05]
    assert p.d.pv_share_pct == (max(free) if free else 0), windows
    assert (p.d.plan.grid_start is None) == bool(free)


async def test_share_drops_when_the_target_rises():
    """Also when no share changes the grid energy: the user expects 0 %."""
    p = auto_plant({h: 9000 for h in range(24)}, target=60)
    await p.run(60)
    assert p.d.pv_share_pct == 100
    plan = next(iter(p.eng.plans.values()))
    p.eng.pv_forecast = p.forecast({h: 0 for h in range(24)})
    p.eng.save_plan(replace(plan, target_soc=95), p.now)
    await p.run(20)
    assert p.d.plan.grid_start and p.d.pv_share_pct == 0


async def test_minimum_charge():
    p = Plant()
    p.soc = 18.0
    p.eng.vehicles["car"].min_soc = 20
    p.eng.set_mode(Mode.OFF)
    await p.run(60)
    assert not p.enabled  # off stays off
    p.eng.set_mode(Mode.SMART)
    await p.run(60)
    assert p.enabled and p.amps == 16 and p.d.reason == "min_soc"
    await p.run(1800)
    assert not p.enabled and p.soc == pytest.approx(20, abs=0.3)
    p.sent.clear()
    p.soc = 19.5  # standby losses do not start a new session
    await p.run(60)
    assert not p.enabled
    p.soc = 18.5
    await p.run(60)
    assert p.enabled and p.d.reason == "min_soc"


async def test_plan_includes_the_minimum_charge():
    p = Plant()
    p.soc = 10.0
    add_plan(p, 10, 80)
    await p.run(20)
    late = p.d.plan
    assert late.boost_end is None
    p.eng.vehicles["car"].min_soc = 40
    await p.run(20)
    plan = p.d.plan
    # 30 % of 60 kWh at 90 %, with 11 kW
    assert plan.boost_kwh == pytest.approx(20, abs=0.2)
    assert plan.boost_end - p.now == pytest.approx(
        timedelta(hours=20 / 11), abs=timedelta(minutes=3))
    assert plan.need_kwh == pytest.approx(late.need_kwh, abs=0.2)
    assert plan.grid_start > late.grid_start + timedelta(hours=1.5)
    assert plan.finish == plan.soft_end
    energy, ends = 0.0, [*(x.start for x in plan.slots[1:]), plan.deadline]
    for slot, end in zip(plan.slots, ends, strict=True):
        assert (slot.kind == "boost") == (slot.start < plan.boost_end)
        energy += slot.planned_w * (end - slot.start).total_seconds() / 3.6e6
    assert energy == pytest.approx(plan.need_kwh, abs=0.3)
    # reality follows: boost, pause, late grid charging
    await p.run(2 * 3600)
    assert not p.enabled and p.soc == pytest.approx(40, abs=0.5)
    assert p.d.plan.boost_end is None
    assert abs(p.d.plan.grid_start - plan.grid_start) < timedelta(minutes=6)
    await p.run(8 * 3600)
    assert p.soc >= 79.5


@pytest.mark.parametrize(("hours", "minimum", "status"), [
    (2, 40, "unreachable"), (1, 60, "unreachable"), (5, 40, "at_risk"),
])
async def test_minimum_charge_with_little_time(hours, minimum, status):
    p = Plant()
    p.soc = 10.0
    p.eng.vehicles["car"].min_soc = minimum
    add_plan(p, 9, 90)
    await p.run(10)
    plan = next(iter(p.eng.plans.values()))
    deadline = p.now + timedelta(hours=hours)
    p.eng.save_plan(replace(plan, weekdays=[], date=deadline.date().isoformat(),
                            time=deadline.strftime("%H:%M")), p.now)
    await p.run(20)
    result = p.d.plan
    assert result.status == status
    possible = 11.04 * (deadline - p.now).total_seconds() / 3600
    assert result.achievable_kwh == pytest.approx(
        min(possible, result.need_kwh), abs=0.4)


async def test_minimum_above_the_plan_target():
    p = Plant()
    p.soc = 10.0
    p.eng.vehicles["car"].min_soc = 50
    add_plan(p, 10, 30)
    await p.run(20)
    assert p.d.plan.grid_start is None and p.d.plan.status == "on_track"
    assert p.d.plan.boost_kwh == pytest.approx(13.3, abs=0.2)
    assert p.d.plan.boost_kwh == pytest.approx(p.d.plan.need_kwh, abs=0.01)


async def test_minimum_charge_and_other_rules():
    p = phase_plant()
    p.soc = 10.0
    p.eng.vehicles["car"].min_soc = 30
    await p.run(200)
    assert p.phases == 3 and p.enabled and p.amps == 16
    p.eng.set_limit(10)  # the limit wins
    await p.run(60)
    assert not p.enabled and p.d.reason == "limit_reached"
    q = Plant()
    q.soc = None  # never guess
    q.eng.vehicles["car"].min_soc = 30
    await q.run(60)
    assert not q.enabled
    with pytest.raises(EngineError, match="min_above_limit"):
        q.eng.save_vehicle(VehicleProfile("b", "B", min_soc=90, limit_soc=80))


async def test_preview_of_a_plan_that_is_not_active():
    p = Plant()
    p.eng.pv_forecast = p.forecast({h: 6000 if h < 4 else 0 for h in range(24)})
    add_plan(p, 10, 80)
    await p.run(20)
    plan = next(iter(p.eng.plans.values()))
    now = p.now - timedelta(seconds=10)
    same = p.eng.preview_plan(plan, now)
    assert same["need_kwh"] == p.d.plan.need_kwh
    assert same["grid_kwh"] == pytest.approx(p.d.plan.grid_kwh, abs=0.1)
    before = p.eng.dump()
    more = p.eng.preview_plan(replace(plan, id="x", target_soc=95, enabled=False), now)
    assert more["need_kwh"] > same["need_kwh"] and more["target_soc"] == 95
    assert p.eng.dump() == before
    with pytest.raises(EngineError, match="deadline_in_past"):
        p.eng.preview_plan(replace(plan, weekdays=[], date="2020-01-01"), now)
    p.eng.settings.update({"auto_pv_share": True})
    assert p.eng.preview_plan(plan, now)["grid_kwh"] <= same["grid_kwh"] + 0.1


async def test_yesterdays_sun_only_guides_the_share():
    p = auto_plant({**{h: 0 for h in range(24)}, 2: 9000, 3: 9000}, target=90, hours=40)
    await p.run(60)
    assert p.d.params["auto_share"]["full_pv_kwh"] > p.d.plan.pv_kwh


async def test_vehicle_limit():
    p = Plant()
    p.eng.vehicles["car"].limit_soc = 52
    p.eng.set_mode(Mode.FAST)
    await p.run(1800)
    assert not p.enabled and p.d.reason == "limit_reached"
    assert p.soc == pytest.approx(52, abs=0.2)


async def test_plan_above_limit():
    """PV stops at the limit, only the plan goes on to its higher target."""
    p = Plant()
    p.soc = 69.0
    p.eng.set_limit(70)
    p.pv = 9000
    add_plan(p, 8, 80)
    await p.run(3 * 3600)
    assert not p.enabled and p.soc == pytest.approx(70, abs=0.3)
    assert p.d.reason == "limit_reached" and "plan_above_limit" in p.d.warnings
    assert p.d.next_action.code == "grid_start"
    p.pv = 0
    await p.run(5 * 3600 - 660)
    assert p.soc == pytest.approx(80, abs=0.6)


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


async def test_energy_is_split_into_pv_and_grid():
    p = Plant(pv_share_pct=0, smoothing_s=0, start_delay_s=10)
    p.phases = 1
    p.pv = p.house + 690  # half of 1380 W
    await p.run(3600)
    e = p.eng.energy
    assert p.kwh > 1.3 and e.pv_kwh + e.grid_kwh == pytest.approx(p.eng.meter.total_kwh)
    assert e.pv_kwh == pytest.approx(e.grid_kwh, rel=0.02)
    session = p.eng.view(p.now)["session"]
    assert session["pv_kwh"] == pytest.approx(e.pv_kwh, abs=0.002)
    # kept over a restart, unplugging does not change it
    before = p.eng.view(p.now)["energy"]
    data, p.eng = p.eng.dump(), Engine("cp1")
    p.eng.load(data, p.now)
    p.plugged = False
    await p.run(20)
    after = p.eng.view(p.now)["energy"]
    assert after["total"]["pv"] == pytest.approx(before["total"]["pv"], abs=0.01)
    assert after["since"] == before["since"]


def test_energy_split_steps_days_and_gaps():
    e, t = EnergySplit(), datetime(2026, 12, 30, 23, 58, tzinfo=UTC)
    # the counter moves once a minute: the share is that of the whole minute
    for grid in (0, 0, 0, 1000, 1000, 1000):
        assert e.add(t, 10, 0, 1000, grid) == 0
    assert e.add(t, 0, 0.4, 1000, 1000) == pytest.approx(0.2)
    # nothing charged any more: the last step of the counter keeps the share
    assert e.add(t, 10, 0.1, 0, 0) == pytest.approx(0.05)
    # feeding in does not make more than 100 %, missing grid data is no sun
    assert e.add(t, 10, 0.1, 1000, -5000) == pytest.approx(0.1)
    e.add(t + timedelta(minutes=5), 10, 0.1, 1000, 1000)
    assert (e.day, e.month) == ("2026-12-31", "2026-12")
    assert e.day_pv_kwh == 0 and e.day_grid_kwh == pytest.approx(0.1)
    assert e.month_pv_kwh == pytest.approx(0.35)
    # after an outage the origin is unknown and counts as grid
    assert e.add(t + timedelta(days=2), 9000, 3.0, 1000, -5000) == 0
    assert e.month == "2027-01" and e.month_grid_kwh == pytest.approx(3.0)
    assert e.pv_kwh == pytest.approx(0.35) and e.grid_kwh == pytest.approx(3.35)


def test_energy_split_is_limited_by_the_measured_pv_power():
    e, t = EnergySplit(), datetime(2026, 12, 23, 18, 0, tzinfo=UTC)
    # the grid meter reports the end of charging before the charger: no sun at night
    e.add(t, 10, 0, 1400, 1700, 0)
    assert e.add(t, 10, 0.1, 1400, 300, 0) == 0
    assert e.add(t, 10, 0.1, 1000, 0, 250) == pytest.approx(0.025)
    # more PV than the car gets: the house comes first
    assert e.add(t, 10, 0.1, 1000, 400, 3000) == pytest.approx(0.06)
    assert e.add(t, 10, 0.1, 1000, 0, -5) == 0
    # without a PV sensor only the balance at the grid connection counts
    assert e.add(t, 10, 0.1, 1000, 400, None) == pytest.approx(0.06)


async def test_measured_pv_power_reaches_the_energy_split():
    p = Plant()
    p.eng.set_mode(Mode.FAST)
    p.override = {"grid_w": Reading.ok(0.0, p.now)}  # contradicts the dark
    for _ in range(60):
        p.override["grid_w"] = Reading.ok(0.0, p.now)
        await p.run(10)
    assert p.eng.energy.grid_kwh > 0.5 and p.eng.energy.pv_kwh == 0


async def test_restart_continues_running_session():
    p = Plant()
    p.pv = 8000
    await p.run(300)
    eng = Engine("cp1")
    eng.load(json.loads(json.dumps(p.eng.dump())), p.now)
    p.eng, count = eng, len(p.sent)
    await p.run(60)
    assert p.enabled and len(p.sent) == count


def restarted(p: Plant) -> None:
    eng = Engine("cp1")
    eng.load(json.loads(json.dumps(p.eng.dump())), p.now)
    p.eng = eng


@pytest.mark.parametrize("restart", [True, False])
async def test_charging_goes_on_when_the_charger_comes_back(restart):
    """After a start of Home Assistant its integration is loaded later."""
    p = Plant()
    p.pv = 8000
    await p.run(300)
    assert p.enabled
    if restart:
        restarted(p)
    gone, count = Reading(None, None, "unavailable"), len(p.sent)
    p.override = dict.fromkeys(
        ("charger_state", "enabled", "set_current_a", "power_w"), gone)
    await p.run(60)
    assert p.d.reason == "charger_unavailable"
    p.override = {}
    await p.run(60)
    assert p.enabled and len(p.sent) == count


async def test_restart_does_not_charge_again_just_below_the_limits():
    p = Plant()
    p.eng.set_limit(51)
    p.eng.set_mode(Mode.FAST)
    await p.run(900)
    assert not p.enabled and p.d.reason == "limit_reached"
    p.soc = 50
    await p.run(60)
    restarted(p)
    await p.run(60)
    assert not p.enabled and p.d.reason == "limit_reached"
    p.eng.min_done = True
    restarted(p)
    assert p.eng.min_done


# -- phases -------------------------------------------------------------------


def phase_plant(**kw) -> Plant:
    p = Plant(**kw)
    p.contactor = True
    p.release = Release(True, "", True, "")
    return p


async def test_phase_down_and_up():
    p = phase_plant(phase_idle_delay_s=3600)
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


async def test_zero_share_prefers_one_phase():
    p = phase_plant(pv_share_pct=0)
    p.pv = 1500
    await p.run(250)
    assert p.phases == 1 and p.enabled and p.amps == 6
    assert p.types().count("enable") == 1  # changed before the start
    p = Plant(pv_share_pct=0)  # no released contactor: three phases stay
    p.pv = 1500
    await p.run(900)
    assert p.enabled and p.phases == 3 and p.amps == 6


@pytest.mark.parametrize(("later", "phases"), [(8000, 3), (1000, 1)])
async def test_forecast_decides_whether_switching_up_pays(later, phases):
    p = phase_plant()
    p.phases, p.contactor = 1, False
    p.pv = 6500
    hours = {0: 6500, 1: later, 2: later, 3: later}
    p.eng.pv_forecast = p.forecast(hours)
    p.now = T0 + timedelta(minutes=55)
    p.eng.pv_forecast.issued = p.now
    await p.run(1000)
    assert p.phases == phases and p.enabled


@pytest.mark.parametrize(("later", "phases"), [(8000, 3), (2500, 1)])
async def test_forecast_decides_whether_switching_down_pays(later, phases):
    p = phase_plant(phase_idle_delay_s=3600)
    p.pv = 3000
    p.eng.pv_forecast = p.forecast({0: 3000, 1: later, 2: later, 3: later})
    p.now = T0 + timedelta(minutes=50)
    p.eng.pv_forecast.issued = p.now
    await p.run(500)
    assert p.phases == phases


async def test_continuous_charges_with_one_phase_at_night():
    p = phase_plant()
    p.eng.set_continuous("always")
    await p.run(700)
    assert p.phases == 1 and p.enabled and p.amps == 6


async def test_rests_on_one_phase_and_switches_before_the_next_start():
    p = phase_plant()
    p.eng.set_mode(Mode.FAST)
    await p.run(1800)
    assert p.phases == 3 and p.enabled
    p.eng.set_mode(Mode.OFF)
    await p.run(110)
    assert p.phases == 3 and p.d.params["phase_change_to"] == 1
    await p.run(100)
    assert p.phases == 1 and not p.enabled
    p.sent.clear()
    p.eng.set_mode(Mode.FAST)  # right away: no 15 minutes on one phase
    await p.run(150)
    assert p.phases == 3 and p.enabled and p.amps == 16
    kinds = p.types()
    assert kinds.count("enable") == 1
    assert kinds.index("phase_request") < kinds.index("enable")


async def test_quick_restart_waits_a_minute_for_three_phases():
    p = phase_plant()
    p.eng.set_mode(Mode.FAST)
    await p.run(300)
    p.eng.set_mode(Mode.OFF)
    while p.phases == 3:
        await p.run(10)
    p.sent.clear()
    p.eng.set_mode(Mode.FAST)
    await p.run(40)
    assert not p.enabled and p.d.reason == "phase_switching"
    await p.run(130)
    assert p.phases == 3 and p.enabled
    kinds = p.types()
    assert kinds.count("enable") == 1 and kinds.count("phase_request") == 1
    assert kinds.index("phase_request") < kinds.index("enable")


@pytest.mark.parametrize("how", ["zero_share", "continuous", "fixed"])
async def test_quick_restart_with_one_phase_switches_first(how):
    p = phase_plant()
    p.eng.set_mode(Mode.FAST)
    await p.run(300)
    p.eng.set_mode(Mode.OFF)
    await p.run(30)
    assert p.phases == 3 and not p.enabled  # two minutes are not over yet
    p.sent.clear()
    if how == "zero_share":
        p.pv = 1500
        p.eng.settings.update({"pv_share_pct": 0, "start_delay_s": 10})
    elif how == "continuous":
        p.eng.set_continuous("once")
    else:
        p.eng.settings.update({"phase_mode": "1"})
    p.eng.set_mode(Mode.FAST if how == "fixed" else Mode.SMART)
    await p.run(110)
    assert p.phases == 1 and p.enabled
    kinds = p.types()
    assert kinds.count("enable") == 1
    assert kinds.index("phase_request") < kinds.index("enable")


async def test_solar_start_picks_the_phases_first():
    p = phase_plant()
    await p.run(300)
    assert p.phases == 1 and not p.enabled  # no sun: resting position
    for pv, phases in ((8000, 3), (3000, 1)):
        p.sent.clear()
        p.pv = pv
        await p.run(400)
        assert p.phases == phases and p.enabled
        assert p.types().count("enable") == 1
        p.pv = 0
        await p.run(1500)
        assert p.phases == 1 and not p.enabled


@pytest.mark.parametrize("state", ["completed", "paused_vehicle"])
async def test_full_car_rests_on_one_phase_without_toggling(state):
    p = phase_plant()
    p.eng.set_mode(Mode.FAST)
    await p.run(1800)
    p.car_efficiency = 0.0
    p.sent.clear()
    for _ in range(700):  # two hours
        p.override["charger_state"] = Reading.ok(state, p.now)
        await p.run(10)
    assert p.phases == 1 and p.types().count("phase_request") == 1
    p.car_efficiency = 1.0  # the car wants energy again, e.g. for preheating
    del p.override["charger_state"]
    await p.run(300)
    assert p.phases == 3 and p.enabled


async def test_fixed_three_phases_stay():
    p = phase_plant(phase_mode="3")
    await p.run(1800)
    assert p.phases == 3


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


async def test_phase_switch_without_interlock():
    p = phase_plant()
    p.interlock = None
    p.eng.set_mode(Mode.FAST)
    await p.run(60)
    assert await fault(p) is None
    kinds = p.types()
    assert kinds[kinds.index("phase_request") - 1] == "disable"
    assert p.phases == 1 and p.enabled


async def test_without_interlock_the_stop_is_still_verified():
    p = phase_plant()
    p.interlock = None
    p.eng.set_mode(Mode.FAST)
    await p.run(60)
    p.react = False
    assert await fault(p) == "stop_timeout"
    assert "phase_request" not in p.types()


async def test_mapped_interlock_without_value_blocks_the_switch():
    p = phase_plant()
    p.override["interlock_ok"] = Reading(None, None, "unavailable")
    await fault(p)
    assert "phase_request" not in p.types() and p.phases == 3


async def test_mode_change_allows_one_quick_phase_change():
    async def seconds_to_one_phase(change) -> float:
        p = phase_plant()
        p.pv = 500
        p.phases, p.contactor = 1, False
        p.eng.set_continuous("always")
        await p.run(120)
        p.eng.set_mode(Mode.FAST)
        while p.phases == 1:
            await p.run(10)
        await p.run(60)  # only shortly on fast
        assert p.enabled and p.phases == 3
        start = p.now
        change(p)
        while p.phases == 3 and p.now - start < timedelta(minutes=30):
            await p.run(10)
        await p.run(120)
        assert p.phases == 1 and p.enabled and p.eng.fsm.fault is None
        assert not p.eng.quick
        return (p.now - start).total_seconds() - 120

    assert await seconds_to_one_phase(lambda p: p.eng.set_mode(Mode.SMART)) <= 90

    def silently(p: Plant) -> None:  # the same change, but not chosen by the user
        p.eng.set_mode(Mode.SMART)
        p.eng.last_choice = None

    assert await seconds_to_one_phase(silently) >= 700


async def test_quick_phase_change_keeps_the_short_pause_and_expires():
    p = phase_plant()
    p.eng.set_mode(Mode.FAST)
    await p.run(60)
    p.eng.settings.update({"phase_mode": "1"})
    while p.phases == 3:
        await p.run(10)
    first = p.eng.fsm.last_switch
    p.eng.settings.update({"phase_mode": "3"})
    while p.phases == 1:
        await p.run(10)
    assert timedelta(seconds=60) <= p.eng.fsm.last_switch - first <= timedelta(minutes=3)
    await p.run(60)
    p.eng.set_continuous("always")
    await p.run(20)
    assert p.eng.quick
    await p.run(300)
    assert not p.eng.quick


def timer(p: Plant, code: str) -> dict | None:
    return next((x for x in p.eng.view(p.now)["timers"] if x["code"] == code), None)


async def test_timers_count_down_to_the_start_and_the_pause():
    p = Plant(start_delay_s=120, stop_delay_s=180, smoothing_s=0)
    p.pv = 9000
    await p.run(30)
    start = timer(p, "start_pv")
    assert start["since"] == T0.isoformat()
    assert start["at"] == (T0 + timedelta(seconds=120)).isoformat()
    await p.run(150)
    assert p.enabled and timer(p, "start_pv") is None
    p.pv = 0
    await p.run(30)
    pause = timer(p, "stop_pv")
    left = datetime.fromisoformat(pause["at"]) - p.now
    assert timedelta(seconds=140) < left <= timedelta(seconds=170)
    codes = [x["at"] for x in p.eng.view(p.now)["timers"]]
    assert codes == sorted(codes)


async def test_timers_during_a_phase_change():
    p = voltage_plant()
    await p.run(60)
    p.eng.settings.update({"phase_mode": "1"})
    seen = []
    for _ in range(12):
        await p.run(10)
        seen += [x["code"] for x in p.eng.view(p.now)["timers"]]
        if p.eng.fsm.state is PhaseState.SETTLE:
            running = timer(p, "phase_settle")
            assert running is None or running["latest"] is False
    assert "phase_stop" in seen and "phase_settle" in seen
    assert timer(p, "phase_pause")  # the next change has to wait


async def test_timer_for_the_missing_confirmation():
    p = Plant()
    p.eng.set_mode(Mode.FAST)
    p.react = False
    await p.run(20)
    ack = next(x for x in p.eng.view(p.now)["timers"] if x["code"] == "ack")
    assert ack["latest"] and ack["command"] in ("enable", "set_current")


def limit_car(p: Plant, limit: float) -> None:
    p.eng.vehicles["car"].limit_soc = limit


async def test_limit_time_with_continuous_charging():
    p = Plant()
    p.eng.set_continuous("always")
    limit_car(p, 60)
    await p.run(120)
    f = p.eng.view(p.now)["limit_forecast"]
    # 3 phases with 6 A are 4.14 kW, 10 % of 60 kWh with 90 % efficiency 6.67 kWh
    assert p.enabled and f["basis"] == "continuous" and f["floor_w"] == 4140
    at = datetime.fromisoformat(f["at"])
    assert at - p.now == pytest.approx(
        timedelta(hours=f["need_kwh"] / 4.14), abs=timedelta(minutes=2))
    assert f["grid_kwh"] == pytest.approx(f["need_kwh"], abs=0.05)
    end = at + timedelta(minutes=3)
    while p.now < end:
        await p.run(60)
    assert p.eng.planning_soc >= 59.9 and not p.enabled
    assert p.eng.view(p.now)["limit_forecast"] is None


async def test_limit_time_follows_the_measured_power():
    p = Plant()
    p.car_efficiency = 0.85
    p.eng.set_mode(Mode.FAST)
    limit_car(p, 80)
    await p.run(120)
    f = p.eng.view(p.now)["limit_forecast"]
    hours = (datetime.fromisoformat(f["at"]) - p.now).total_seconds() / 3600
    assert hours == pytest.approx(f["need_kwh"] / (16 * 690 * 0.85 / 1000), rel=0.02)


async def test_limit_time_needs_a_reason_to_charge():
    p = Plant()
    limit_car(p, 80)
    await p.run(20)
    f = p.eng.view(p.now)["limit_forecast"]  # Smart without forecast
    assert f["at"] is None and f["until"] is None and f["problem"] == "no_forecast"
    p.eng.pv_forecast = p.forecast(dict.fromkeys(range(-1, 73), 0.0))
    await p.run(20)
    f = p.eng.view(p.now)["limit_forecast"]  # no sun expected
    assert f["at"] is None and f["until"] and f["soc_end"] == pytest.approx(50, abs=0.5)
    p.eng.set_mode(Mode.OFF)
    await p.run(20)
    assert p.eng.view(p.now)["limit_forecast"] is None


def test_limit_time_adds_plan_and_sun():
    now = datetime(2026, 12, 23, 18, tzinfo=UTC)
    slots = [SurplusSlot(now + timedelta(minutes=15 * i), now + timedelta(
        minutes=15 * (i + 1)), 0, 300, 0, -300) for i in range(96)]
    deadline = now + timedelta(hours=12)
    plan = PlanResult("p", PlanStatus.ON_TRACK, deadline, deadline, need_kwh=10)

    def run(need: float, sunny: list[float], **kw) -> LimitForecast:
        return forecast_limit(
            LimitForecast(80, need, "smart"), slots, sunny, max_w=11000,
            kwh_per_pct=0.6, soc=50, **kw)

    dark = [0.0] * 96
    inside = run(10, dark, plan=plan, plan_w=10000)
    assert deadline - timedelta(minutes=16) <= inside.at <= deadline
    assert run(12, dark, plan=plan, plan_w=10000).at is None  # the plan ends before
    after = run(12, [0.0] * 60 + [4000.0] * 36, plan=plan, plan_w=10000)
    assert after.at == now + timedelta(hours=15, minutes=30)
    boost = run(5.5, dark, boost_kwh=5.5)
    assert boost.at == now + timedelta(minutes=30)
    fast = LimitForecast(80, 20, "fast")
    fast = forecast_limit(fast, slots, dark, max_w=10000, kwh_per_pct=0.6, soc=50)
    assert fast.at == now + timedelta(hours=2)


def voltage_plant(**kw) -> Plant:
    p = phase_plant(**kw)
    p.contact, p.interlock = False, None
    p.eng.set_mode(Mode.FAST)
    return p


async def test_voltages_confirm_the_switch():
    p = voltage_plant()
    await p.run(60)
    assert await fault(p) is None
    assert p.phases == 1 and p.enabled
    sent = [r for r in p.eng.pipeline.journal if r.type == "phase_request"]
    assert [r.status for r in sent] == ["acknowledged"]


async def test_old_voltages_do_not_switch_but_do_not_lock():
    p = voltage_plant()
    await p.run(60)
    p.volts_ts = p.now
    await p.run(100)
    assert await fault(p) is None
    assert "phase_request" not in p.types() and p.phases == 3 and p.enabled
    assert "phase_feedback_stale" in p.d.warnings
    p.volts_ts = None
    await p.run(120)
    assert p.phases == 1


async def test_voltages_frozen_during_the_switch_lock():
    p = voltage_plant()
    p.eng.settings.update({"phase_mode": "1"})
    while "phase_request" not in p.types():
        await p.run(10)
    p.volts, p.volts_ts = Reading.ok(230.0, p.now - timedelta(seconds=20)), p.now
    await p.run(120)
    assert p.eng.fsm.fault == "feedback_stale" and not p.enabled


async def test_stuck_contactor_is_seen_in_the_voltages():
    p = voltage_plant()
    p.stuck = True
    assert await fault(p) == "contactor_stuck"


@pytest.mark.parametrize(("l2", "l3", "expected"), [
    (230.0, 228.0, True), (7.0, 4.0, False), (230.0, 4.0, None), (120.0, 120.0, None)])
def test_voltage_feedback_needs_both_phases(l2, l3, expected):
    now = datetime(2026, 12, 23, tzinfo=UTC)
    old = now - timedelta(seconds=50)
    reading = voltage_feedback(Reading.ok(l2, now), Reading.ok(l3, old))
    assert reading.value is expected and reading.updated == old
    assert (reading.error is None) == (expected is not None)
    assert not voltage_feedback(Reading.ok(l2, now), Reading()).configured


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


async def test_change_is_cancelled_only_before_the_contactor_command():
    for seconds in (20, 50):
        p = phase_plant()
        p.eng.settings.update({"phase_mode": "1"})
        for _ in range(seconds // 10):
            await p.run(10)
        commanded = "phase_request" in p.types()
        assert p.eng.fsm.busy and p.eng.fsm.switching is commanded
        assert commanded is (seconds == 50)
        p.eng.fsm.cancel(p.now)
        restarted(p)
        assert p.eng.fsm.locked is commanded  # without waiting for the verification
        await p.run(200)
        assert p.eng.fsm.position == (3 if commanded else 1)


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


def manual_plant(**settings) -> Plant:
    """Release as in the product: before the activation only by the manual mode."""
    p = Plant(**settings)
    p.eng.mode = Mode.OFF
    return p


async def test_manual_current_without_charging_then_start_and_end():
    p = manual_plant()
    await p.run(20)
    p.eng.start_manual(p.now)
    await p.run(30)
    assert not p.sent  # taking over changes nothing
    p.eng.set_manual(p.now, current_a=10)
    await p.run(20)
    assert p.amps == 10 and p.types() == ["set_current"] and not p.enabled
    p.eng.set_manual(p.now, enable=True)
    await p.run(10)
    assert p.enabled and p.d.reason == "manual"
    p.eng.set_manual(p.now, current_a=13)
    await p.run(10)
    p.eng.set_manual(p.now, current_a=8)  # no pause of 30 s between single commands
    await p.run(20)
    assert p.amps == 8 and {r.source for r in p.sent} == {"manual"}
    p.eng.end_manual()
    await p.run(30)
    assert not p.enabled and p.eng.manual is None and p.d.reason == "off"
    with pytest.raises(EngineError, match="manual_not_active"):
        p.eng.set_manual(p.now, enable=True)


async def test_manual_ends_by_time_off_and_vehicle_change():
    for end in ("time", "off", "vehicle"):
        p = manual_plant()
        await p.run(10)
        p.eng.start_manual(p.now)
        p.eng.set_manual(p.now, enable=True)
        await p.run(60)
        assert p.enabled
        if end == "off":
            p.eng.set_mode(Mode.OFF)
        elif end == "vehicle":
            p.eng.start_guest(p.now)
        await p.run(900 if end == "time" else 20)
        assert not p.enabled and p.eng.manual is None


async def test_manual_keeps_limits():
    p = manual_plant(max_current_a=13, grid_limit_w=5500)
    await p.run(10)
    p.eng.start_manual(p.now)
    for amps in (5, 14):
        with pytest.raises(EngineError, match="invalid_current"):
            p.eng.set_manual(p.now, current_a=amps)
    with pytest.raises(EngineError, match="phase_evidence_missing"):
        p.eng.set_manual(p.now, phases=1)
    p.eng.set_manual(p.now, enable=True, current_a=13)
    await p.run(60)
    assert p.amps == 7  # (5500 - 300) / 690


async def test_changes_by_hand_are_the_test_of_the_phases():
    p = phase_plant()
    p.eng.mode = Mode.OFF
    await p.run(200)
    done = []

    async def switch(phases: int) -> None:
        p.eng.set_manual(p.now, phases=phases)
        for _ in range(20):
            await p.run(10)
            done.append(p.eng.phase_tested)

    p.eng.start_manual(p.now)
    await switch(3)
    await switch(1)
    assert [x for x in done if x] == [3, 1]
    done.clear()
    p.stuck = True  # the contactor does not follow
    await switch(3)
    assert p.eng.fsm.locked and not any(done)


async def test_automatic_changes_are_no_test():
    p = phase_plant()
    p.eng.set_mode(Mode.FAST)
    p.contactor, p.phases = False, 1
    seen = []
    for _ in range(40):
        await p.run(10)
        seen.append(p.eng.phase_tested)
    assert p.phases == 3 and not any(seen)


async def test_manual_never_starts_again_on_its_own():
    p = manual_plant()
    await p.run(10)
    p.eng.start_manual(p.now)
    p.eng.set_manual(p.now, enable=True)
    await p.run(30)
    p.enabled, p.enabled_ts = False, p.now  # car full or stopped by somebody else
    await p.run(60)
    assert not p.enabled and p.types().count("enable") == 1
    p.eng.set_manual(p.now, enable=True)
    await p.run(20)
    assert p.enabled
    p.plugged = False
    await p.run(20)
    p.plugged = True
    await p.run(60)
    assert not p.enabled
    p.plugged = False
    await p.run(10)
    with pytest.raises(EngineError, match="no_vehicle"):
        p.eng.set_manual(p.now, enable=True)


async def test_manual_phase_change_uses_the_safe_sequence():
    p = manual_plant()
    p.contactor, p.phases = False, 1
    p.release = Release(True, "", True, "released")
    await p.run(10)
    p.eng.start_manual(p.now)
    p.eng.set_manual(p.now, enable=True, current_a=8)
    await p.run(30)
    assert p.enabled and p.phases == 1
    p.eng.set_manual(p.now, phases=3)
    await p.run(150)
    assert p.phases == 3 and p.enabled and p.amps == 8
    assert p.types() == ["set_current", "enable", "disable", "phase_request", "enable"]
    p.eng.set_manual(p.now, phases=1)
    p.stuck = True
    await p.run(200)
    assert p.eng.fsm.locked and not p.enabled
    with pytest.raises(EngineError, match="safety_lockout"):
        p.eng.set_manual(p.now, enable=True)
    p.eng.acknowledge_fault(p.now)
    await p.run(120)
    assert not p.enabled and p.types().count("phase_request") == 2


async def test_manual_end_waits_for_a_running_phase_change():
    p = manual_plant()
    p.contactor, p.phases = False, 1
    p.release = Release(True, "", True, "released")
    await p.run(10)
    p.eng.start_manual(p.now)
    p.eng.set_manual(p.now, phases=3)
    await p.run(20)
    assert p.eng.fsm.busy
    p.eng.end_manual()
    await p.run(20)
    assert p.eng.manual is not None
    await p.run(120)
    assert p.eng.manual is None and not p.eng.fsm.locked and p.phases == 3


async def test_manual_stops_after_a_restart():
    p = manual_plant()
    await p.run(10)
    p.eng.start_manual(p.now)
    p.eng.set_manual(p.now, enable=True)
    await p.run(30)
    assert p.enabled
    fresh = Engine("cp1")
    fresh.load(json.loads(json.dumps(p.eng.dump())), p.now)
    p.eng = fresh
    await p.run(30)
    assert not p.enabled and p.eng.manual is None


async def test_manual_takes_over_commands_on_their_way():
    p = Plant()
    p.eng.mode = Mode.FAST
    await p.run(40)
    p.react = False
    p.enabled, p.amps = False, 6.0
    p.eng.pipeline.invalidate()
    p.eng.pipeline.last_dispatch.clear()
    await p.run(10)  # sent, but not read back yet
    assert p.types()[-2:] == ["set_current", "enable"] and not p.enabled
    p.eng.start_manual(p.now)
    assert p.eng.manual.current_a == 16 and p.eng.manual.enable
