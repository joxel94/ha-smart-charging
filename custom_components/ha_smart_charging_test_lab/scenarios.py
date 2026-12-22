"""Built-in example scenarios."""

from __future__ import annotations

from typing import Any

SUNNY = [0, 0, 0, 0, 0, 60, 400, 1300, 2900, 4800, 6500, 7800, 8500, 8600, 8100, 7000,
         5400, 3600, 1900, 700, 120, 0, 0, 0]
CLOUDY = [0, 0, 0, 0, 0, 20, 150, 500, 1000, 1700, 2300, 2700, 2900, 2800, 2600, 2200,
          1700, 1100, 600, 200, 30, 0, 0, 0]
LOAD = [220, 210, 200, 200, 210, 250, 450, 600, 450, 380, 350, 500, 700, 450, 360, 350,
        420, 650, 800, 700, 550, 450, 350, 260]
CAR: dict[str, Any] = {
    "id": "auto", "name": "Testauto", "capacity_kwh": 60, "phases": 3,
    "max_current_a": 16, "max_power_w": 11000, "efficiency": 0.9,
}
SMALL: dict[str, Any] = {
    "id": "stadtauto", "name": "Stadtauto 1P", "capacity_kwh": 36, "phases": 1,
    "max_current_a": 16, "max_power_w": 3700, "efficiency": 0.88,
}


def _scenario(name: str, start: str, pv: list[int], **extra: Any) -> dict[str, Any]:
    return {
        "name": name, "start": start, "timezone": "Europe/Berlin",
        "inputs": extra.pop("inputs", {}), "faults": extra.pop("faults", {}),
        "forecast": {"mode": "profile", "pv": pv, "load": LOAD},
        "settings": extra.pop("settings", {}), "mode": extra.pop("mode", "smart"),
        "vehicles": [CAR, SMALL], "vehicle_id": extra.pop("vehicle_id", "auto"),
        "plans": extra.pop("plans", []), "guest": extra.pop("guest", None),
    }


SCENARIOS: dict[str, dict[str, Any]] = {
    "sunny": _scenario("Sonnig", "2026-06-15T08:00:00+02:00", SUNNY,
                       inputs={"soc": 40}),
    "cloudy": _scenario("Bewölkt", "2026-06-15T09:00:00+02:00", CLOUDY,
                        inputs={"soc": 40}, settings={"auto_pv_share": True}),
    "deadline": _scenario(
        "Abfahrt 07:00", "2026-06-15T20:00:00+02:00", SUNNY, inputs={"soc": 45},
        plans=[{"id": "p1", "vehicle_id": "auto", "time": "07:00", "target_soc": 80,
                "weekdays": [0, 1, 2, 3, 4]}]),
    "guest": _scenario(
        "Gast 12 kWh bis 18 Uhr", "2026-06-15T10:00:00+02:00", CLOUDY,
        guest={"name": "Besuch", "target_kwh": 12,
               "end_time": "2026-06-15T18:00:00+02:00"}),
    "phase_switch": _scenario(
        "Phasenwechsel", "2026-06-15T07:30:00+02:00", SUNNY, inputs={"soc": 30},
        settings={"phase_mode": "auto"}),
    "sensor_fault": _scenario(
        "Netzsensor fällt aus", "2026-06-15T12:00:00+02:00", SUNNY,
        inputs={"soc": 40}, faults={"grid_w": {"kind": "unavailable"}}),
    "contactor_stuck": _scenario(
        "Schütz klebt", "2026-06-15T12:00:00+02:00", SUNNY,
        inputs={"soc": 40, "contactor_fault": "stuck"}, settings={"phase_mode": "1"}),
}
