"""Simulated clock, inputs and plant around the original charging engine.

This module has no Home Assistant dependency and no access to any device.
"""

from __future__ import annotations

import asyncio
import copy
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from custom_components.ha_smart_charging.core.engine import Engine, EngineError, run_cycle
from custom_components.ha_smart_charging.core.forecast import ForecastSeries, build_series
from custom_components.ha_smart_charging.core.models import (
    ChargePlan,
    Mode,
    Reading,
    Release,
    Snapshot,
    VehicleProfile,
    from_dict,
    jsonable,
)
from custom_components.ha_smart_charging.core.settings import (
    Settings,
    specs_as_dict,
)
from custom_components.ha_smart_charging.core.validation import finite

from .dry_run import DryRunCommandSink
from .scenarios import SCENARIOS

INSTANCE = "testlab"
HISTORY = 60
LOG_SIZE = 500
MAX_STEPS = 3000


class In(NamedTuple):
    group: str
    default: Any
    min: float | None = None
    max: float | None = None
    step: float | None = None
    unit: str | None = None
    choices: tuple[str, ...] | None = None
    computed: bool = False  # calculated by the plant model in closed loop


INPUTS: dict[str, In] = {
    # simulation
    "closed_loop": In("simulation", True),
    "follow_profile": In("simulation", True),
    "pv_factor": In("simulation", 100, 0, 200, 5, "%"),
    "ack_mode": In("simulation", "ok", choices=("ok", "timeout", "error", "offline")),
    "ack_delay_s": In("simulation", 0, 0, 300, 1, "s"),
    "control_released": In("simulation", True),
    "forecast_age_h": In("simulation", 0, 0, 72, 1, "h"),
    # grid / PV
    "grid_w": In("grid", 300, -30000, 30000, 50, "W", computed=True),
    "pv_w": In("grid", 0, 0, 30000, 50, "W"),
    "house_w": In("grid", 300, 0, 20000, 50, "W"),
    # wallbox
    "vehicle_connected": In("wallbox", True),
    "charger_state": In("wallbox", "connected", choices=(
        "free", "connected", "charging", "paused_charger", "paused_vehicle",
        "completed", "fault"), computed=True),
    "enabled": In("wallbox", False),
    "set_current_a": In("wallbox", 6, 0, 32, 1, "A"),
    "power_w": In("wallbox", 0, 0, 25000, 10, "W", computed=True),
    "session_kwh": In("wallbox", 0, 0, 200, 0.1, "kWh", computed=True),
    "hw_min_current_a": In("wallbox", 6, 6, 32, 1, "A"),
    "hw_max_current_a": In("wallbox", 16, 6, 32, 1, "A"),
    "hw_current_step_a": In("wallbox", 1, 0.1, 5, 0.1, "A"),
    "voltage_l1": In("wallbox", 230, 0, 260, 1, "V", computed=True),
    "voltage_l2": In("wallbox", 230, 0, 260, 1, "V", computed=True),
    "voltage_l3": In("wallbox", 230, 0, 260, 1, "V", computed=True),
    "current_l1": In("wallbox", 0, 0, 40, 0.1, "A", computed=True),
    "current_l2": In("wallbox", 0, 0, 40, 0.1, "A", computed=True),
    "current_l3": In("wallbox", 0, 0, 40, 0.1, "A", computed=True),
    # vehicle
    "soc": In("vehicle", 50, 0, 100, 1, "%"),
    "vehicle_limit_soc": In("vehicle", 100, 10, 100, 1, "%"),
    "vehicle_power_factor": In("vehicle", 100, 0, 100, 1, "%"),
    # contactor
    "contactor_present": In("contactor", True),
    "contactor_target": In("contactor", "3", choices=("1", "3")),
    "contactor_feedback": In("contactor", "3", choices=("1", "3"), computed=True),
    "interlock_ok": In("contactor", True),
    "contactor_delay_s": In("contactor", 1, 0, 300, 1, "s"),
    "contactor_fault": In("contactor", "none", choices=(
        "none", "stuck", "wrong_voltage", "offline")),
}
FAULTS = ("unknown", "unavailable", "nan", "stale")
# inputs whose reading can be made faulty
READINGS = tuple(
    f.name for f in Snapshot.__dataclass_fields__.values()
    if not f.name.startswith("hw_") and f.name != "range_km"
)


class SimulationError(ValueError):
    """Refused input with ``field|code`` text."""


def check_input(key: str, value: Any) -> Any:
    """Accept only plain values, so entity ids can never become inputs."""
    if (spec := INPUTS.get(key)) is None:
        raise SimulationError(f"{key}|unknown_input")
    if spec.choices:
        if str(value) not in spec.choices:
            raise SimulationError(f"{key}|invalid_choice")
        return str(value)
    if isinstance(spec.default, bool):
        if not isinstance(value, bool):
            raise SimulationError(f"{key}|invalid_type")
        return value
    number = finite(value)
    if number is None:
        raise SimulationError(f"{key}|invalid_type")
    if spec.min is None or spec.max is None or not spec.min <= number <= spec.max:
        raise SimulationError(f"{key}|out_of_range")
    return int(number) if number.is_integer() else number


def check_forecast(raw: Any, tz: ZoneInfo) -> dict[str, Any]:
    """Day profile (24 values) or explicit points with timestamps."""
    if not isinstance(raw, dict):
        raise SimulationError("forecast|invalid_type")
    if raw.get("mode") == "series":
        points = raw.get("points")
        if not isinstance(points, list) or not 1 <= len(points) <= 2000:
            raise SimulationError("forecast|invalid_series")
        clean = []
        for point in points:
            try:
                start = _time(point["start"], tz).isoformat()
                pv = None if point.get("pv_w") in (None, "") else float(point["pv_w"])
                load = None if point.get("load_w") in (None, "") else float(
                    point["load_w"])
            except (KeyError, TypeError, ValueError, AttributeError) as err:
                raise SimulationError("forecast|invalid_series") from err
            for value in (pv, load):
                if value is not None and not 0 <= value <= 100000:
                    raise SimulationError("forecast|out_of_range")
            clean.append({"start": start, "pv_w": pv, "load_w": load})
        return {"mode": "series", "points": clean}
    result: dict[str, Any] = {"mode": "profile"}
    for key in ("pv", "load"):
        values = raw.get(key)
        if values is None:
            result[key] = None
            continue
        numbers = [finite(v) for v in values] if isinstance(values, list) else []
        if len(numbers) != 24 or any(n is None or not 0 <= n <= 100000 for n in numbers):
            raise SimulationError("forecast|invalid_profile")
        result[key] = numbers
    return result


def _time(value: Any, tz: ZoneInfo) -> datetime:
    parsed = datetime.fromisoformat(str(value))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    return parsed.astimezone(UTC)


class Simulation:
    """Complete Test Lab state. ``perform`` is the only entry for actions."""

    def __init__(self) -> None:
        self.custom: dict[str, dict[str, Any]] = {}
        self.sink = DryRunCommandSink(self)
        self.running = False
        self.speed = 60  # simulated seconds per real second
        self.step_s = 10
        self.history: list[dict[str, Any]] = []
        self.load_scenario("sunny")

    # -- scenario ---------------------------------------------------------

    def load_scenario(self, key: str) -> None:
        scenario = SCENARIOS.get(key) or self.custom.get(key)
        if scenario is None:
            raise SimulationError("scenario|unknown_scenario")
        self.apply(scenario)
        self.scenario = key

    def apply(self, scenario: dict[str, Any]) -> None:
        """Validate everything first; a broken import changes nothing."""
        try:
            tz = ZoneInfo(scenario.get("timezone", "Europe/Berlin"))
            now = _time(scenario["start"], tz)
        except (ZoneInfoNotFoundError, KeyError, ValueError) as err:
            raise SimulationError("start|invalid_time") from err
        inputs = {k: spec.default for k, spec in INPUTS.items()}
        for key, value in (scenario.get("inputs") or {}).items():
            inputs[key] = check_input(key, value)
        forecast = check_forecast(scenario.get("forecast") or {}, tz)
        faults = {k: self._check_fault(k, v)
                  for k, v in (scenario.get("faults") or {}).items()}
        engine = Engine(INSTANCE, Settings(scenario.get("settings")), str(tz))
        engine.mode = Mode(scenario.get("mode", "smart"))
        for vehicle in scenario.get("vehicles") or []:
            engine.vehicles[vehicle["id"]] = from_dict(VehicleProfile, vehicle)
        engine.vehicle_id = scenario.get("vehicle_id")
        if engine.vehicle_id not in engine.vehicles:
            engine.vehicle_id = next(iter(engine.vehicles), None)
        for plan in scenario.get("plans") or []:
            engine.plans[plan["id"]] = from_dict(ChargePlan, plan)
        self.tz, self.now, self.inputs, self.faults = tz, now, inputs, faults
        self.forecast, self.engine = forecast, engine
        self.changed: dict[str, datetime] = {}
        self.responses: list[tuple[datetime, str, Any]] = []
        self.log: list[dict[str, Any]] = []
        self.history = []
        self.running = False
        self.scenario = "import"
        self._plant(0)
        if guest := scenario.get("guest"):
            self._start_guest(dict(guest))

    def as_scenario(self, name: str) -> dict[str, Any]:
        guest = None
        if g := self.engine.guest:
            guest = {k: v for k, v in jsonable(g).items()
                     if k not in ("started", "start_kwh", "profile_id") and v is not None}
        return jsonable({
            "name": name, "start": self.now, "timezone": str(self.tz),
            "inputs": self.inputs, "faults": self.faults, "forecast": self.forecast,
            "settings": self.engine.settings.as_dict(), "mode": self.engine.mode,
            "vehicles": list(self.engine.vehicles.values()),
            "vehicle_id": self.engine.vehicle_id,
            "plans": list(self.engine.plans.values()), "guest": guest,
        })

    # -- inputs -----------------------------------------------------------

    @staticmethod
    def _check_fault(key: str, fault: Any) -> dict[str, Any]:
        if key not in READINGS:
            raise SimulationError(f"{key}|unknown_input")
        if not isinstance(fault, dict) or fault.get("kind") not in FAULTS:
            raise SimulationError(f"{key}|unknown_fault")
        age = finite(fault.get("age_s", 3600))
        if age is None or age < 0:
            raise SimulationError(f"{key}|out_of_range")
        return {"kind": fault["kind"], "age_s": age}

    def set_input(self, key: str, value: Any) -> None:
        if self.inputs.get(key) != value:
            self.inputs[key] = value
            self.changed[key] = self.now

    def _series(self, key: str) -> ForecastSeries | None:
        """Forecast as the engine receives it."""
        issued = self.now - timedelta(hours=self.inputs["forecast_age_h"])
        if self.forecast["mode"] == "series":
            pairs = [(p["start"], p[f"{key}_w"]) for p in self.forecast["points"]
                     if p[f"{key}_w"] is not None]
        else:
            if (profile := self.forecast[key]) is None:
                return None
            first = self.now.replace(minute=0, second=0, microsecond=0)
            pairs = [
                (t, profile[t.astimezone(self.tz).hour])
                for t in (first + timedelta(hours=h) for h in range(-1, 72))]
        return build_series(pairs, "W", self.tz, issued, "Test Lab") if pairs else None

    def _actual(self, key: str) -> float | None:
        """Real value belonging to the forecast curve, linearly smoothed."""
        series = self._series(key)
        if series is None:
            return None
        half = timedelta(minutes=30)
        return series.average(self.now - half, self.now + half) or series.average(
            self.now, self.now + timedelta(minutes=1))

    def snapshot(self) -> Snapshot:
        """Inputs plus injected faults in the format of the real adapter."""
        i = self.inputs
        snap = Snapshot(
            hw_min_current_a=i["hw_min_current_a"],
            hw_max_current_a=i["hw_max_current_a"],
            hw_current_step_a=i["hw_current_step_a"])
        contactor = ("contactor_feedback", "interlock_ok")
        for key in READINGS:
            if key in contactor and not i["contactor_present"]:
                continue
            value = i[key]
            if key == "contactor_feedback":
                value = value == "3"
            reading = Reading.ok(value, self.now)
            if key in contactor and i["contactor_fault"] == "offline":
                reading = Reading(None, self.now, "unavailable")
            if fault := self.faults.get(key):
                kind = fault["kind"]
                if kind == "stale":
                    reading.updated = self.now - timedelta(seconds=fault["age_s"])
                elif kind == "nan":
                    reading = Reading.ok(float("nan"), self.now)
                    if key in ("enabled", "vehicle_connected", "charger_state",
                               *contactor):
                        reading = Reading(None, self.now, "nan")
                else:
                    reading = Reading(None, self.now, kind)
            setattr(snap, key, reading)
        return snap

    def release(self) -> Release:
        """Simulated release. It has no meaning outside of the Test Lab."""
        i = self.inputs
        return Release(
            i["control_released"],
            "released" if i["control_released"] else "observation_mode",
            i["contactor_present"],
            "released" if i["contactor_present"] else "phase_hardware_missing")

    # -- plant ------------------------------------------------------------

    def schedule_response(self, kind: str, value: Any) -> None:
        delay = self.inputs["ack_delay_s"]
        if kind == "phase_request":
            self.set_input("contactor_target", str(value))
            delay = self.inputs["contactor_delay_s"]
            if self.inputs["contactor_fault"] in ("stuck", "offline"):
                return
        self.responses.append((self.now + timedelta(seconds=delay), kind, value))

    def _respond(self) -> None:
        for item in list(self.responses):
            due, kind, value = item
            if due > self.now:
                continue
            self.responses.remove(item)
            if kind == "phase_request":
                self.set_input("contactor_feedback", str(value))
            elif kind == "set_current":
                self.set_input("set_current_a", value)
            else:
                self.set_input("enabled", kind == "enable")

    def _plant(self, dt: float) -> None:
        """Physical reaction: power, currents, energy, SOC and grid balance."""
        i = self.inputs
        if i["follow_profile"]:
            pv, load = self._actual("pv"), self._actual("load")
            if pv is not None:
                self.set_input("pv_w", round(pv * i["pv_factor"] / 100))
            if load is not None:
                self.set_input("house_w", round(load))
        if not i["closed_loop"]:
            return
        eng, soc = self.engine, i["soc"]
        phases, max_a, max_w = eng.vehicle_limits()
        connected = 3 if not i["contactor_present"] else int(i["contactor_feedback"])
        if not i["contactor_present"]:
            connected = int(eng.settings.installed_phases)
        used = min(phases, connected)
        full = eng.guest is None and soc >= min(100, i["vehicle_limit_soc"])
        active = i["enabled"] and i["vehicle_connected"] and not full
        if i["charger_state"] == "fault":
            active = False
        amps = 0.0
        if active and i["set_current_a"] >= 6:
            amps = min(i["set_current_a"], max_a, max_w * 1.01 / (230 * used))
            amps *= i["vehicle_power_factor"] / 100
        power = amps * 230 * used
        energy = i["power_w"] * dt / 3_600_000
        if not i["vehicle_connected"]:
            self.set_input("session_kwh", 0)
        elif energy:
            self.set_input("session_kwh", round(i["session_kwh"] + energy, 5))
            if vehicle := eng.vehicle:
                gain = 100 * energy * vehicle.efficiency / vehicle.capacity_kwh
                self.set_input("soc", min(100, round(soc + gain, 5)))
        state = "free" if not i["vehicle_connected"] else (
            "charging" if power > 0 else "completed" if full else "connected")
        if i["charger_state"] != "fault":
            self.set_input("charger_state", state)
        for number in (1, 2, 3):
            live = number == 1 or connected == 3
            if i["contactor_fault"] == "wrong_voltage" and number > 1:
                live = not live
            self.set_input(f"voltage_l{number}", 230 if live else 0)
            self.set_input(f"current_l{number}", round(amps, 2) if number <= used else 0)
        self.set_input("power_w", round(power))
        self.set_input("grid_w", round(i["house_w"] + power - i["pv_w"]))

    # -- execution --------------------------------------------------------

    async def evaluate(self) -> None:
        """One run of the unchanged production engine with a dry-run sink."""
        self.engine.tz = self.tz
        self.engine.pv_forecast = self._series("pv")
        self.engine.load_forecast = self._series("load")
        snap = self.snapshot()
        records = await run_cycle(self.engine, self.now, snap, self.release(), self.sink)
        self._respond()
        decision = jsonable(self.engine.decision)
        plan = decision.get("plan")
        if plan:
            plan = {k: v for k, v in plan.items() if k != "slots"}
        self.log.append({
            "ts": self.now.isoformat(), "inputs": dict(self.inputs),
            "faults": copy.deepcopy(self.faults), "decision": {**decision, "plan": plan},
            "phase_state": self.engine.fsm.state.value, "commands": jsonable(records),
        })
        del self.log[:-LOG_SIZE]

    def _remember(self) -> None:
        keep = ("engine", "inputs", "faults", "changed", "responses", "now", "forecast",
                "scenario", "log")
        self.history.append({
            k: list(self.log) if k == "log" else copy.deepcopy(getattr(self, k))
            for k in keep})
        del self.history[:-HISTORY]

    async def advance(self, steps: int, step_s: float) -> None:
        if not 1 <= steps <= MAX_STEPS or not 1 <= step_s <= 900:
            raise SimulationError("steps|out_of_range")
        self._remember()
        for index in range(steps):
            self.now += timedelta(seconds=step_s)
            self._respond()
            self._plant(step_s)
            await self.evaluate()
            if index % 10 == 9:
                await asyncio.sleep(0)  # keep the host responsive

    def _jump(self, when: datetime) -> None:
        """Clock change without simulating the time in between."""
        self.now = when
        self.engine.controller.reset()
        self.engine.pipeline.invalidate()
        self.engine.pipeline.last_dispatch.clear()
        self.engine.pipeline.conflict_until = None
        self.engine.meter.last = None
        self.engine.fsm.last_switch = None
        self.responses.clear()
        self._plant(0)

    # -- actions ----------------------------------------------------------

    def _start_guest(self, data: dict[str, Any]) -> None:
        if data.pop("save_profile", None):
            key = uuid4().hex
            self.engine.guest_profiles[key] = {
                "id": key, "name": data.get("name") or "Gast",
                "phases": int(data.get("phases", 3)),
                "max_current_a": float(data.get("max_current_a", 16))}
        if data.get("end_time"):
            data["end_time"] = _time(data["end_time"], self.tz)
        self.engine.start_guest(self.now, **data)

    def preview(self, data: dict[str, Any]) -> dict[str, Any]:
        return self.engine.preview_plan(
            from_dict(ChargePlan, {"id": "", **data}), self.now)

    async def perform(self, action: str, data: dict[str, Any]) -> Any:
        """Run one user action. Raises SimulationError or EngineError."""
        eng = self.engine
        if action == "export_log":
            return {"scenario": self.as_scenario("Protokoll"), "log": self.log,
                    "journal": jsonable(eng.pipeline.journal)}
        if action == "export_scenario":
            return self.as_scenario(str(data.get("name") or "Export"))
        if action == "step":
            await self.advance(int(data.get("steps", 1)),
                               float(data.get("step_s", self.step_s)))
            return None
        if action == "step_back":
            if not self.history:
                raise SimulationError("|no_history")
            for key, value in self.history.pop().items():
                setattr(self, key, value)
            self.running = False
            return None
        if action == "run":
            speed, step = int(data.get("speed", self.speed)), int(
                data.get("step_s", self.step_s))
            if not 1 <= speed <= 3600 or not 1 <= step <= 900:
                raise SimulationError("speed|out_of_range")
            self.speed, self.step_s, self.running = speed, step, True
            return None
        if action == "pause":
            self.running = False
            return None
        if action == "reset":
            key = self.scenario
            self.load_scenario(key if key in SCENARIOS or key in self.custom else "sunny")
        elif action == "load_scenario":
            self.load_scenario(str(data.get("key")))
        elif action == "import_scenario":
            scenario = data.get("scenario")
            if not isinstance(scenario, dict):
                raise SimulationError("scenario|invalid_type")
            try:
                self.apply(scenario)
            except (KeyError, TypeError, AttributeError) as err:
                raise SimulationError("scenario|invalid_type") from err
        elif action == "save_scenario":
            name = str(data.get("name") or "").strip()[:60]
            if not name:
                raise SimulationError("name|required")
            self.custom[uuid4().hex] = self.as_scenario(name)
            return None
        elif action == "delete_scenario":
            if self.custom.pop(str(data.get("key")), None) is None:
                raise SimulationError("scenario|unknown_scenario")
            return None
        else:
            self._remember()
            self._change(action, data)
        self._plant(0)
        await self.evaluate()
        return None

    def _change(self, action: str, data: dict[str, Any]) -> None:
        eng = self.engine
        if action == "set_inputs":
            for key, value in {k: check_input(k, v) for k, v in data.items()}.items():
                self.set_input(key, value)
                if key == "contactor_target" and self.inputs["contactor_fault"] == "none":
                    self.schedule_response("phase_request", int(value))
        elif action == "set_fault":
            key = str(data.get("key"))
            if data.get("kind") in (None, "none"):
                self.faults.pop(key, None)
            else:
                self.faults[key] = self._check_fault(key, data)
        elif action == "set_forecast":
            self.forecast = check_forecast(data, self.tz)
        elif action == "set_time":
            try:
                if data.get("timezone"):
                    self.tz = ZoneInfo(str(data["timezone"]))
                self._jump(_time(data["time"], self.tz))
            except (ZoneInfoNotFoundError, KeyError, ValueError) as err:
                raise SimulationError("time|invalid_time") from err
        elif action == "restart":
            stored = eng.dump()
            self.engine = Engine(INSTANCE, tz=str(self.tz))
            self.engine.load(stored, self.now)
        elif action == "set_mode":
            eng.set_mode(Mode(data["mode"]))
        elif action == "select_vehicle":
            eng.select_vehicle(data["vehicle_id"])
        elif action == "save_vehicle":
            eng.save_vehicle(from_dict(VehicleProfile, {"id": uuid4().hex, **data}))
        elif action == "delete_vehicle":
            eng.delete_vehicle(data["vehicle_id"])
        elif action == "save_plan":
            eng.save_plan(from_dict(ChargePlan, {"id": uuid4().hex, **data}), self.now)
        elif action == "delete_plan":
            eng.delete_plan(data["id"])
        elif action == "start_guest":
            self._start_guest(dict(data))
        elif action == "end_guest":
            eng.end_guest()
        elif action == "delete_guest_profile":
            eng.guest_profiles.pop(data["profile_id"], None)
        elif action == "start_override":
            until = data.get("until")
            eng.start_override(self.now, _time(until, self.tz) if until else None,
                               data.get("limit_kwh"))
        elif action == "cancel_override":
            eng.cancel_override()
        elif action == "set_continuous":
            if data.get("value") not in ("off", "once", "always"):
                raise SimulationError("value|invalid_type")
            eng.set_continuous(data["value"])
        elif action == "set_limit":
            limit = finite(data.get("limit_soc"))
            if limit is None or not 10 <= limit <= 100:
                raise SimulationError("limit_soc|out_of_range")
            eng.set_limit(limit)
        elif action == "update_settings":
            eng.settings.update(data["settings"])
        elif action == "acknowledge_fault":
            eng.acknowledge_fault(self.now)
        else:
            raise SimulationError("|unknown_action")

    # -- view -------------------------------------------------------------

    def view(self) -> dict[str, Any]:
        view = self.engine.view(self.now)
        view.update(
            kind="testlab", name="Test Lab", specs=specs_as_dict(),
            inputs=dict(self.inputs),
            input_specs={k: v._asdict() for k, v in INPUTS.items()},
            faults=self.faults, fault_kinds=FAULTS, readings=READINGS,
            sim_forecast=self.forecast, scenario=self.scenario,
            scenarios=[
                *({"key": k, "name": s["name"], "custom": False}
                  for k, s in SCENARIOS.items()),
                *({"key": k, "name": s["name"], "custom": True}
                  for k, s in self.custom.items())],
            running=self.running, speed=self.speed, step_s=self.step_s,
            can_step_back=bool(self.history), log=self.log[-30:],
        )
        return view


__all__ = ["EngineError", "Simulation", "SimulationError"]
