"""Pure building blocks."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.ha_smart_charging.core.endtime import EndTimeRegulator
from custom_components.ha_smart_charging.core.forecast import (
    ErrorTracker,
    ForecastSeries,
    add_series,
    build_series,
    parse_series,
    surplus_slots,
)
from custom_components.ha_smart_charging.core.models import ChargePlan, Reading, Snapshot
from custom_components.ha_smart_charging.core.planner import (
    ac_energy_kwh,
    compute_plan,
    next_deadline,
)
from custom_components.ha_smart_charging.core.settings import Settings, SettingsError
from custom_components.ha_smart_charging.core.surplus import available_surplus, pv_current
from custom_components.ha_smart_charging.core.validation import (
    ChargerCapabilities,
    number,
    to_kwh,
    to_watts,
)

T0 = datetime(2026, 6, 15, 8, 0, tzinfo=UTC)
CAP = ChargerCapabilities(6, 16, 1)
BERLIN = ZoneInfo("Europe/Berlin")


def test_surplus_sign_convention():
    assert available_surplus(4140, -500, 200) == 4440  # exporting while charging
    assert available_surplus(0, 1000, 200) == -1200  # importing


@pytest.mark.parametrize(
    ("surplus", "share", "per_a", "expected"),
    [
        (1379, 1.0, 230, None), (1380, 1.0, 230, 6), (2000, 1.0, 230, 8),
        (99999, 1.0, 230, 16), (4139, 1.0, 690, None), (4140, 1.0, 690, 6),
        (1035, 0.75, 230, 6), (1034, 0.75, 230, None), (690, 0.5, 230, 6),
        (689, 0.5, 230, None), (-500, 0.0, 230, None), (0, 0.0, 230, None),
        (1, 0.0, 230, 6), (1, 0.0, 690, 6), (1, 0.05, 230, None), (1700, 0.75, 230, 8),
    ],
)
def test_pv_current(surplus, share, per_a, expected):
    assert pv_current(surplus, share, per_a, CAP) == expected


def test_raster():
    cap = ChargerCapabilities.build(
        Settings({"min_current_a": 6, "max_current_a": 15, "current_step_a": 2}),
        Snapshot())
    assert cap.max_a == 14
    assert cap.floor(5.9) is None
    assert cap.floor(9.9) == 8
    assert cap.is_valid(8) and not cap.is_valid(9) and not cap.is_valid(16)


def test_hardware_limits_win():
    snap = Snapshot(hw_min_current_a=6, hw_max_current_a=13, hw_current_step_a=1)
    assert ChargerCapabilities.build(Settings(), snap).max_a == 13
    assert not ChargerCapabilities.build(Settings(), snap, 5).valid


def test_reading_quality():
    assert number(Reading.ok(float("nan"), T0)) is None
    assert number(Reading.ok("abc", T0)) is None
    assert number(Reading.ok(True, T0)) is None
    assert number(Reading.ok(5, T0), T0 + timedelta(seconds=91), 90) is None
    assert number(Reading.ok(5, T0), T0 + timedelta(seconds=90), 90) == 5
    assert number(Reading(5, T0, "unavailable")) is None


def test_units():
    assert to_watts(1.5, "kW") == 1500
    assert to_kwh(1500, "Wh") == 1.5
    with pytest.raises(ValueError):
        to_watts(1, "A")


def test_settings_validation_is_atomic():
    s = Settings()
    for changes in ({"pv_share_pct": 50, "min_current_a": 5}, {"nope": 1},
                    {"min_current_a": 12, "max_current_a": 8}, {"auto_pv_share": 1},
                    {"grid_reserve_w": "nan"}):
        with pytest.raises(SettingsError):
            s.update(changes)
    assert s.pv_share_pct == 100


# -- forecast ----------------------------------------------------------------


def test_gap_is_not_stretched():
    f = build_series([(T0, 1000), (T0 + timedelta(hours=1), 1000),
                      (T0 + timedelta(hours=5), 1000)], "W", UTC, T0, "x")
    assert f.average(T0 + timedelta(hours=1), T0 + timedelta(hours=2)) == 1000
    assert f.average(T0 + timedelta(hours=3), T0 + timedelta(hours=4)) is None


def test_units_and_shapes_are_equivalent():
    iso = [(T0 + timedelta(hours=h)).isoformat() for h in range(3)]
    shapes = [
        ({t: 2.0 for t in iso}, "kW"), ({t: 2000 for t in iso}, "Wh"),
        ([{"start": t, "value": 2000} for t in iso], "W"),
        ({"forecast": [[t, 2] for t in iso]}, "kWh"),
        ([{"datetime": T0.timestamp() + 3600 * h, "power": 2} for h in range(3)], "kW"),
    ]
    for data, unit in shapes:
        f = parse_series(data, unit, UTC, T0, "x")
        assert f.average(T0, T0 + timedelta(hours=3)) == pytest.approx(2000)


def test_naive_timestamps_use_local_zone():
    f = parse_series({"2026-06-15T10:00:00": 1}, "kW", BERLIN, T0, "x")
    assert f.points[0][0] == T0


def test_forecast_quality():
    f = build_series([(T0, 1)], "W", UTC, T0, "x")
    assert f.problem(T0, 6) is None
    assert f.problem(T0 + timedelta(hours=7), 6) == "forecast_stale"
    assert f.problem(T0 + timedelta(hours=2), 6) == "forecast_expired"
    assert ForecastSeries().problem(T0, 6) == "forecast_missing"


def test_planes_are_summed_once():
    a = build_series([(T0, 1000)], "W", UTC, T0, "a")
    b = build_series([(T0, 400)], "W", UTC, T0, "b")
    assert add_series([a, b]).average(T0, T0 + timedelta(hours=1)) == 1400


def test_surplus_slots_margin_and_fallback():
    pv = build_series([(T0, 5000)], "W", UTC, T0, "pv")
    slots = surplus_slots(T0, T0 + timedelta(hours=2), pv, None, 300, 0.2)
    assert slots[0].surplus_w == 3700
    assert slots[-1].pv_w is None and slots[-1].surplus_w == 0


def test_learned_uncertainty():
    e = ErrorTracker()
    pv = build_series([(T0 + timedelta(hours=h), 1000) for h in range(8)],
                      "W", UTC, T0, "pv")
    for minute in range(7 * 60):
        e.update(T0 + timedelta(minutes=minute), 500, pv)
    assert e.uncertainty(20) == pytest.approx(0.5)
    assert ErrorTracker().uncertainty(20) == 0.2


# -- planning ----------------------------------------------------------------


def test_ac_energy():
    assert ac_energy_kwh(80, 50, 60, 0.9) == pytest.approx(20)
    assert ac_energy_kwh(50, 80, 60, 0.9) == 0


def test_dst():
    spring = ChargePlan("p", "v", "02:30", 80, date="2027-03-28")
    now = datetime(2027, 3, 27, 12, tzinfo=UTC)
    # 02:30 does not exist, it becomes 03:30 CEST
    assert next_deadline(spring, now, BERLIN) == datetime(2027, 3, 28, 1, 30, tzinfo=UTC)
    weekly = ChargePlan("p", "v", "07:00", 80, weekdays=[5, 6])
    first = next_deadline(weekly, now - timedelta(hours=10), BERLIN)
    second = next_deadline(weekly, first, BERLIN)
    assert (second - first) == timedelta(hours=23)


def plan(need, hours, pv=None, **kw):
    deadline = T0 + timedelta(hours=hours)
    series = build_series([(T0 + timedelta(hours=h), w) for h, w in (pv or {}).items()],
                          "W", UTC, T0, "pv")
    slots = surplus_slots(T0, deadline, series, None, 0, 0)
    args = {"plan_id": "p", "now": T0, "deadline": deadline, "need_kwh": need,
            "slots": slots, "share": 1.0, "w_per_a": 690.0, "cap": CAP, "plan_a": 15,
            "max_power_w": 11040, "buffer": timedelta(minutes=10), "phases": 3}
    return compute_plan(**(args | kw))


def test_grid_as_late_as_possible():
    r = plan(10.35, 10)
    assert r.status == "on_track"
    assert r.soft_end == T0 + timedelta(hours=9, minutes=50)
    assert r.grid_start == T0 + timedelta(hours=8, minutes=50)
    assert r.finish == r.soft_end
    assert (r.pv_kwh, r.grid_kwh) == (0, 10.35)


def test_pv_first_reduces_grid():
    r = plan(20, 12, {2: 6000, 3: 6000})
    assert r.pv_kwh == pytest.approx(11.04, abs=0.01)  # 8 A * 690 W for two hours
    assert r.grid_kwh == pytest.approx(8.96, abs=0.01)
    assert r.grid_start > T0 + timedelta(hours=10)
    enough = plan(8, 12, {2: 6000, 3: 6000})
    assert enough.grid_start is None and enough.grid_kwh == 0


def test_short_pv_window_is_ignored():
    slots = surplus_slots(T0, T0 + timedelta(hours=5), build_series(
        [(T0 + timedelta(minutes=15 * n), 6000 if n == 8 else 0) for n in range(20)],
        "W", UTC, T0, "pv"), None, 0, 0)
    assert plan(5, 5, slots=slots).pv_kwh == 0


def test_pv_energy_stops_at_the_limit():
    r = plan(20, 12, {2: 6000, 3: 6000}, pv_max_kwh=3)
    assert r.pv_kwh == pytest.approx(3, abs=0.01)
    assert r.grid_kwh == pytest.approx(17, abs=0.01)


def test_at_risk_and_unreachable():
    assert plan(10.7, 1).status == "at_risk"
    r = plan(50, 2)
    assert r.status == "unreachable" and r.achievable_kwh == pytest.approx(22.08)
    assert plan(0, 2).status == "reached"


# -- end time regulator --------------------------------------------------------


def test_endtime_hold_band_and_rate():
    r, s = EndTimeRegulator(), Settings()
    soft, dead = T0 + timedelta(hours=5), T0 + timedelta(hours=5, minutes=10)
    now = T0

    def go(minutes, late):
        nonlocal now
        now += timedelta(minutes=minutes)
        need = 10 * ((soft - now).total_seconds() / 3600 + late / 60)
        return r.update(now, need, 10000, soft, dead, s)

    assert go(1, 4) is False  # inside the band
    assert go(1, 7) is True
    assert go(1, -7) is True  # hold time
    assert go(10, -4) is True  # hysteresis
    assert go(1, -7) is False
    assert go(11, 7) is False  # two changes per hour used up
    assert go(1, 12) is True  # departure itself at risk
    assert r.escalated
