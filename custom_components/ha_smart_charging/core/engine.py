"""One engine per charge point: state, decision, phases and commands.

It gets a snapshot and hands commands to a sink, without knowing Home Assistant.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .controller import Controller
from .energy import EnergySplit
from .forecast import ErrorTracker, ForecastSeries
from .models import (
    ChargePlan,
    ChargerState,
    ChargeSession,
    CommandRecord,
    CommandType,
    ControlDecision,
    GuestSession,
    Manual,
    Mode,
    Override,
    PlanStatus,
    Release,
    Snapshot,
    VehicleProfile,
    from_dict,
    jsonable,
)
from .phase_fsm import PhaseSwitch, feedback_fresh
from .pipeline import CommandPipeline, CommandSink
from .planner import PlanRequest, ac_energy_kwh, next_deadline
from .settings import Settings
from .timers import running_timers
from .validation import flag, is_stale, number

# time in which a chosen mode may change the phases without the long waits
QUICK_CHANGE = timedelta(minutes=5)
GUEST_PLAN = "guest"
MANUAL_TIME = timedelta(minutes=15)  # without input the manual operation ends
VEHICLE_PLUG_STATES = {
    ChargerState.CONNECTED, ChargerState.CHARGING, ChargerState.PAUSED_CHARGER,
    ChargerState.PAUSED_VEHICLE, ChargerState.COMPLETED,
}


class EngineError(ValueError):
    """Refused user action with a translatable code."""


@dataclass(slots=True)
class EnergyMeter:
    """Monotonic charge energy from the session counter or integrated power."""

    total_kwh: float = 0.0
    last_session: float | None = None
    last: datetime | None = None
    estimated: bool = True

    def update(self, now: datetime, snap: Snapshot, power_w: float | None) -> float:
        before = self.total_kwh
        session = number(snap.session_kwh)
        if snap.session_kwh.configured:
            self.estimated = False
            if session is not None:
                if self.last_session is not None:
                    delta = session - self.last_session
                    # a smaller value means that the charger started a new session
                    self.total_kwh += session if delta < 0 else delta
                self.last_session = session
        else:
            self.estimated = True
            if self.last is not None and power_w:
                dt = min(120.0, max(0.0, (now - self.last).total_seconds()))
                self.total_kwh += power_w * dt / 3_600_000
        self.last = now
        return self.total_kwh - before


class Engine:
    def __init__(
        self, charge_point: str, settings: Settings | None = None, tz: str = "UTC"
    ) -> None:
        self.charge_point = charge_point
        self.settings = settings or Settings()
        self.tz = ZoneInfo(tz)
        self.mode = Mode.OFF
        self.vehicles: dict[str, VehicleProfile] = {}
        self.plans: dict[str, ChargePlan] = {}
        self.guest_profiles: dict[str, dict[str, Any]] = {}
        self.vehicle_id: str | None = None
        self.guest: GuestSession | None = None
        self.override: Override | None = None
        self.manual: Manual | None = None
        self.continuous_once = False
        self.session: ChargeSession | None = None
        self.meter = EnergyMeter()
        self.energy = EnergySplit()
        self.errors = ErrorTracker()
        self.fsm = PhaseSwitch()
        self.pipeline = CommandPipeline(charge_point)
        self.controller = Controller()
        self.pv_forecast: ForecastSeries | None = None
        self.load_forecast: ForecastSeries | None = None
        self.last_choice: tuple[Any, ...] | None = None
        self.quick_until: datetime | None = None
        self.forecast_problem: str | None = "forecast_missing"
        self.load_problem: str | None = "forecast_missing"
        self.soc: float | None = None
        self.soc_meter = 0.0
        self.planning_soc: float | None = None
        self.decision: ControlDecision | None = None
        self.below_min = self.min_done = False
        self.snapshot = Snapshot()
        self.release = Release()

    # -- derived ----------------------------------------------------------

    @property
    def vehicle(self) -> VehicleProfile | None:
        return None if self.guest else self.vehicles.get(self.vehicle_id or "")

    @property
    def active_id(self) -> str | None:
        return GUEST_PLAN if self.guest else self.vehicle_id

    @property
    def forecast_ok(self) -> bool:
        return self.forecast_problem is None

    @property
    def load_ok(self) -> bool:
        return self.load_problem is None

    def vehicle_limits(self) -> tuple[int, float, float]:
        """(phases, max current, max power) of the active vehicle."""
        if self.guest:
            return self.guest.phases, self.guest.max_current_a, float("inf")
        if v := self.vehicle:
            return v.phases, v.max_current_a, v.max_power_w
        return 3, float("inf"), float("inf")

    @property
    def continuous(self) -> bool:
        """Smart charges without interruption, at least with minimum current."""
        return self.continuous_once or bool(self.vehicle and self.vehicle.continuous)

    def soc_limit(self, snap: Snapshot) -> float:
        own = self.vehicle.limit_soc if self.vehicle else 100.0
        return min(own, self.car_limit(snap))

    def _min_soc(self) -> float:
        if (v := self.vehicle) is None:
            return 0.0
        return min(v.min_soc, self.soc_limit(self.snapshot))

    def boost_kwh(self) -> float:
        """Energy that is charged at once because of the minimum charge."""
        if not self.below_min or self.planning_soc is None or self.vehicle is None:
            return 0.0
        return ac_energy_kwh(self._min_soc(), self.planning_soc,
                             self.vehicle.capacity_kwh, self.vehicle.efficiency)

    def _check_min(self) -> None:
        """Below the minimum charge; a new start needs one percent less again."""
        low, soc = self._min_soc(), self.planning_soc
        if soc is None or low <= 0 or soc >= low:
            self.min_done = self.min_done or self.below_min
            self.below_min = False
        elif not self.min_done or soc < low - 1:
            self.below_min, self.min_done = True, False

    @staticmethod
    def car_limit(snap: Snapshot) -> float:
        car = number(snap.vehicle_limit_soc)
        return 100.0 if car is None else car

    @staticmethod
    def is_connected(snap: Snapshot) -> bool | None:
        if snap.vehicle_connected.configured:
            return flag(snap.vehicle_connected)
        if snap.charger_state.error:
            return None
        return snap.charger_state.value in VEHICLE_PLUG_STATES

    def guest_kwh(self) -> float:
        return self.meter.total_kwh - self.guest.start_kwh if self.guest else 0.0

    def guest_finished(self, now: datetime) -> str | None:
        if (g := self.guest) is None:
            return None
        done = self.guest_kwh()
        if g.target_kwh is not None and done >= g.target_kwh - 0.005:
            return "guest_target_reached"
        if g.limit_kwh is not None and done >= g.limit_kwh:
            return "guest_limit_reached"
        if g.end_time and now >= g.end_time:
            return "guest_time_over"
        if g.limit_minutes and now >= g.started + timedelta(minutes=g.limit_minutes):
            return "guest_time_over"
        return None

    def plan_requests(self, now: datetime) -> list[PlanRequest]:
        """Energy demands with deadline of the active vehicle or guest."""
        if g := self.guest:
            if g.target_kwh is None or g.end_time is None or g.end_time <= now:
                return []
            need = max(0.0, g.target_kwh - self.guest_kwh())
            return [PlanRequest(GUEST_PLAN, g.end_time, need, target_kwh=g.target_kwh)]
        if (v := self.vehicle) is None:
            return []
        requests = []
        for plan in self.plans.values():
            if plan.vehicle_id != v.id:
                continue
            if request := self._plan_request(plan, v, now):
                requests.append(request)
        return requests

    def _plan_request(
        self, plan: ChargePlan, v: VehicleProfile, now: datetime
    ) -> PlanRequest | None:
        if (deadline := next_deadline(plan, now, self.tz)) is None:
            return None
        request = PlanRequest(
            plan.id, deadline, target_soc=plan.target_soc,
            kwh_per_pct=v.capacity_kwh / v.efficiency / 100,
        )
        if self.planning_soc is None:
            request.problem = PlanStatus.NO_SOC
            return request
        # the own limit only stops PV charging, the car's limit is final
        target = min(plan.target_soc, self.car_limit(self.snapshot))
        request.pv_max_kwh = ac_energy_kwh(
            self.soc_limit(self.snapshot), self.planning_soc,
            v.capacity_kwh, v.efficiency)
        request.need_kwh = ac_energy_kwh(
            target, self.planning_soc, v.capacity_kwh, v.efficiency)
        return request

    def preview_plan(self, plan: ChargePlan, now: datetime) -> dict[str, Any]:
        """What a plan would do, also before it is saved or active."""
        if (v := self.vehicle) is None or plan.vehicle_id != v.id:
            raise EngineError("unknown_vehicle")
        if not plan.weekdays and not plan.date:
            raise EngineError("plan_needs_date")
        request = self._plan_request(replace(plan, enabled=True), v, now)
        if request is None:
            raise EngineError("deadline_in_past")
        return dict(jsonable(self.controller.preview(self, request, now)))

    # -- control cycle ----------------------------------------------------

    def step(
        self, now: datetime, snap: Snapshot, release: Release
    ) -> list[CommandRecord]:
        """Evaluate once. Returned records must be passed to the sink."""
        dt = (now - self.meter.last).total_seconds() if self.meter.last else 0.0
        self.snapshot, self.release = snap, release
        power = number(snap.power_w)
        gained = self.meter.update(now, snap, power)
        self._forecast_quality(now, snap)
        self._track_soc(now, snap)
        solar = self.energy.add(
            now.astimezone(self.tz), max(0.0, dt), gained, power,
            number(snap.grid_w, now, self.settings.max_measurement_age_s),
            number(snap.pv_w))
        self._track_session(now, snap, min(120.0, max(0.0, dt)), gained, solar)
        self._expire(now)
        self._check_min()
        self._track_manual(now, snap)
        self._track_choice(now)

        if release.control and release.phase:
            self.fsm.supervise(now, snap, self.settings)
        elif self.fsm.busy:
            self.fsm.lock("release_lost", now)
        else:
            self.fsm.position = None  # unsupervised: learn it anew after a release
        decision, cap = self.controller.evaluate(self, snap, release, now)

        wish = None
        if decision.phases_target != decision.phases_active:
            if not (release.control and release.phase):
                wish = decision.phases_target
            elif self.fsm.can_request(
                now, snap, self.settings,
                bool(self.manual) or self.quick or "phase_rest" in decision.params):
                self.fsm.request(decision.phases_target, now)
                self.quick_until = None  # only for one change
            elif not self.fsm.busy and not self.fsm.locked:
                fresh = feedback_fresh(snap, now, self.settings.max_measurement_age_s)
                decision.warnings.append(
                    "phase_switch_waiting" if fresh else "phase_feedback_stale")
        contactor = self.fsm.step(now, snap, self.settings)
        if self.fsm.busy or self.fsm.locked:
            decision.reason = "phase_switching" if self.fsm.busy else "safety_lockout"
            decision.limit = "phase" if self.fsm.busy else "safety"
            if decision.enable is not None:
                decision.enable = False
            decision.current_a, decision.target_power_w = None, 0.0
            decision.allowed_grid_w = 0.0
        if self.pipeline.adapter_fault:
            decision.warnings.append("adapter_fault")
        if self.pipeline.conflict_until and now < self.pipeline.conflict_until:
            decision.warnings.append("external_conflict")
        if self.guest and self.meter.estimated:
            decision.warnings.append("energy_estimated")
        self.decision = decision
        self.pipeline.reconcile(now, snap, self.settings)
        records = self.pipeline.plan(
            now, decision, snap, self.settings, cap, release,
            locked=self.fsm.locked, contactor=contactor, phase_wish=wish,
        )
        if (self.manual and self.manual.ending and flag(snap.enabled) is False
                and not self.fsm.busy):
            self.manual = None
            self.controller.reset()
        return records

    def _track_choice(self, now: datetime) -> None:
        """Another mode chosen by the user allows one phase change without long waits.

        The short pause that protects the contactor still applies, and so does
        the check whether the change is worth it.
        """
        choice = (self.mode, self.continuous, self.override is not None,
                  self.settings.phase_mode)
        if self.last_choice is not None and choice != self.last_choice:
            self.quick_until = now + QUICK_CHANGE
        self.last_choice = choice
        if self.quick_until and now >= self.quick_until:
            self.quick_until = None

    @property
    def quick(self) -> bool:
        return self.quick_until is not None

    def _track_manual(self, now: datetime, snap: Snapshot) -> None:
        """Nothing in the manual operation starts charging again on its own."""
        if (m := self.manual) is None:
            return
        m.ending = m.ending or now >= m.until
        enabled = flag(snap.enabled)
        if self.fsm.locked:
            m.enable, m.phases = False, None
        elif (snap.charger_state.value == ChargerState.FAULT
                or self.is_connected(snap) is False):
            m.enable = False
        elif self.fsm.busy:
            m.running = False  # stopped on purpose, continues after the change
        elif m.enable and enabled:
            m.running = True
        elif m.running and enabled is False:
            # the car, the charger or another control ended it
            m.enable = m.running = False

    def _forecast_quality(self, now: datetime, snap: Snapshot) -> None:
        age = self.settings.forecast_max_age_h
        pv, load = self.pv_forecast, self.load_forecast
        self.forecast_problem = pv.problem(now, age) if pv else "forecast_missing"
        self.load_problem = load.problem(now, age) if load else "forecast_missing"
        actual = number(snap.pv_w, now, 3600)
        self.errors.update(now, actual, pv if self.forecast_ok else None)

    def _track_soc(self, now: datetime, snap: Snapshot) -> None:
        """Measured SOC plus energy since then. The sum is only an estimate."""
        v = self.vehicle
        measured = number(snap.soc)
        if v is None or measured is None or not 0 <= measured <= 100 or is_stale(
            snap.soc, now, self.settings.soc_max_age_h * 3600
        ):
            self.soc = self.planning_soc = None
            return
        if measured != self.soc:
            self.soc, self.soc_meter = measured, self.meter.total_kwh
        charged = (self.meter.total_kwh - self.soc_meter) * v.efficiency
        self.planning_soc = min(100.0, measured + 100 * charged / v.capacity_kwh)

    def _track_session(
        self, now: datetime, snap: Snapshot, dt: float, gained: float,
        solar: float,
    ) -> None:
        connected = self.is_connected(snap)
        if connected is None:
            return
        if not connected:
            # a guest may be prepared before plugging in, so only unplugging ends it
            if self.session is not None and self.guest:
                self.end_guest()
            if self.session is not None:
                self.continuous_once = False
            self.session = None
            return
        if self.session is None:
            self.session = ChargeSession(now, self.meter.total_kwh - gained)
        if snap.charger_state.value == ChargerState.CHARGING:
            self.session.charging_s += dt
        self.session.pv_kwh += solar

    def _expire(self, now: datetime) -> None:
        o = self.override
        if o and (
            (o.until and now >= o.until)
            or (o.limit_kwh and self.meter.total_kwh - o.start_kwh >= o.limit_kwh)
        ):
            self.cancel_override()
        for plan in self.plans.values():
            if plan.enabled and not plan.weekdays and not next_deadline(
                plan, now, self.tz
            ):
                plan.enabled = False

    # -- user actions -----------------------------------------------------

    def start_manual(self, now: datetime) -> None:
        """Take over the present state, so that starting changes nothing."""
        enabled = flag(self.snapshot.enabled)
        amps = number(self.snapshot.set_current_a)
        if self.fsm.locked:
            raise EngineError("safety_lockout")
        if enabled is None or amps is None or self.snapshot.charger_state.error:
            raise EngineError("charger_unavailable")
        # commands on their way count more than the old read-back
        waiting = self.pipeline.pending
        if (sent := waiting.get("set_current")) and sent.value is not None:
            amps = float(sent.value)
        if sent := waiting.get("enable"):
            enabled = sent.type is CommandType.ENABLE
        self.manual = Manual(now + MANUAL_TIME, amps, enabled)
        self.pipeline.retries.clear()

    def set_manual(
        self, now: datetime, enable: bool | None = None,
        current_a: float | None = None, phases: int | None = None,
    ) -> None:
        m, s = self.manual, self.settings
        if m is None or m.ending:
            raise EngineError("manual_not_active")
        if self.fsm.locked:
            raise EngineError("safety_lockout")
        if enable and self.is_connected(self.snapshot) is not True:
            raise EngineError("no_vehicle")
        if current_a is not None and not s.min_current_a <= current_a <= s.max_current_a:
            raise EngineError("invalid_current")
        if phases is not None and not self.release.phase:
            raise EngineError(self.release.phase_reason)
        if enable is not None:
            m.enable, m.running = enable, False
        if current_a is not None:
            m.current_a = current_a
        if phases is not None:
            m.phases = phases
        m.until = now + MANUAL_TIME
        self.pipeline.retries.clear()

    def end_manual(self) -> None:
        if self.manual:
            self.manual.ending = True

    def _switch_vehicle(self) -> None:
        self.end_manual()
        self.controller.reset()
        self.pipeline.invalidate()
        self.override = None
        self.continuous_once = False
        self.soc = self.planning_soc = None
        self.soc_meter = self.meter.total_kwh

    def set_mode(self, mode: Mode) -> None:
        self.end_manual()
        if self.override:
            self.cancel_override()
        self.mode = mode

    def select_vehicle(self, vehicle_id: str | None) -> None:
        if vehicle_id is not None and vehicle_id not in self.vehicles:
            raise EngineError("unknown_vehicle")
        if vehicle_id == self.vehicle_id and self.guest is None:
            return
        self.guest, self.vehicle_id = None, vehicle_id
        self._switch_vehicle()

    def start_guest(self, now: datetime, **data: Any) -> None:
        profile = self.guest_profiles.get(data.get("profile_id") or "")
        merged = {**(profile or {}), **{k: v for k, v in data.items() if v is not None}}
        merged.pop("id", None)
        end = merged.get("end_time")
        if end and end <= now:
            raise EngineError("end_time_in_past")
        self.guest = GuestSession(
            name=merged.pop("name", None) or "Gast", started=now,
            start_kwh=self.meter.total_kwh, **merged,
        )
        self._switch_vehicle()

    def end_guest(self) -> None:
        if self.guest:
            self.guest = None
            self._switch_vehicle()

    def start_override(
        self, now: datetime, until: datetime | None, limit_kwh: float | None
    ) -> None:
        if until is None and limit_kwh is None:
            raise EngineError("override_needs_limit")
        if self.mode is Mode.OFF:
            raise EngineError("mode_off")
        if until and until <= now:
            raise EngineError("end_time_in_past")
        self.end_manual()
        self.override = Override(now, self.meter.total_kwh, until, limit_kwh)

    def cancel_override(self) -> None:
        """Back to Smart with a fresh plan evaluation."""
        self.override = None
        self.mode = Mode.SMART
        self.controller.reset()

    def set_continuous(self, value: str) -> None:
        """``off``, ``once`` (until unplugged) or ``always`` (saved per vehicle)."""
        if value == "always" and self.vehicle is None:
            raise EngineError("no_saved_vehicle")
        self.continuous_once = value == "once"
        if self.vehicle:
            self.vehicle.continuous = value == "always"

    def set_limit(self, limit_soc: float) -> None:
        if self.vehicle is None:
            raise EngineError("no_saved_vehicle")
        self.vehicle.limit_soc = limit_soc
        self.controller.limit_latched = False

    def save_vehicle(self, vehicle: VehicleProfile) -> None:
        if vehicle.min_soc > vehicle.limit_soc:
            raise EngineError("min_above_limit")
        self.vehicles[vehicle.id] = vehicle
        if self.vehicle_id is None and self.guest is None:
            self.select_vehicle(vehicle.id)
        elif vehicle.id == self.vehicle_id and self.guest is None:
            self._switch_vehicle()

    def delete_vehicle(self, vehicle_id: str) -> None:
        if vehicle_id not in self.vehicles:
            raise EngineError("unknown_vehicle")
        del self.vehicles[vehicle_id]
        self.plans = {k: p for k, p in self.plans.items() if p.vehicle_id != vehicle_id}
        if self.vehicle_id == vehicle_id:
            self.vehicle_id = next(iter(self.vehicles), None)
            if self.guest is None:
                self._switch_vehicle()

    def save_plan(self, plan: ChargePlan, now: datetime) -> None:
        if plan.vehicle_id not in self.vehicles:
            raise EngineError("unknown_vehicle")
        if not plan.weekdays and not plan.date:
            raise EngineError("plan_needs_date")
        if plan.enabled and next_deadline(plan, now, self.tz) is None:
            raise EngineError("deadline_in_past")
        self.plans[plan.id] = plan

    def delete_plan(self, plan_id: str) -> None:
        if self.plans.pop(plan_id, None) is None:
            raise EngineError("unknown_plan")

    def acknowledge_fault(self, now: datetime) -> None:
        if refusal := self.fsm.acknowledge(self.snapshot, now):
            raise EngineError(refusal)
        self.controller.reset()

    # -- views and persistence --------------------------------------------

    def flow(self, now: datetime) -> dict[str, float | None]:
        """Balanced power split: PV + import = house + car + export.

        The grid meter is the reference. The house is calculated from PV; only
        without PV measurement a house sensor is used to calculate PV instead.
        """
        snap, age = self.snapshot, self.settings.max_measurement_age_s
        empty = dict.fromkeys(("pv_w", "import_w", "house_w", "car_w", "export_w"))
        grid, car = number(snap.grid_w, now, age), number(snap.power_w)
        if car is None and flag(snap.enabled) is False:
            car = 0.0
        if grid is None or car is None:
            return empty
        car, pv, house = max(0.0, car), number(snap.pv_w), number(snap.house_w)
        result = {**empty, "import_w": max(0.0, grid), "export_w": max(0.0, -grid),
                  "car_w": car}
        if pv is not None:
            house = max(0.0, grid + max(0.0, pv) - car)
        elif house is None:
            return result
        # readings arrive at different times: PV closes the balance, never below 0
        pv = max(0.0, house + car - grid)
        return {**result, "pv_w": pv, "house_w": pv + grid - car}

    def view(self, now: datetime) -> dict[str, Any]:
        """Complete JSON state for the user interface."""
        session = None
        if s := self.session:
            session = {
                "started": s.started, "kwh": round(self.meter.total_kwh - s.start_kwh, 3),
                "charging_s": round(s.charging_s), "pv_kwh": round(s.pv_kwh, 3),
                "estimated": self.meter.estimated,
            }
        guest = None
        if self.guest:
            guest = {**jsonable(self.guest), "charged_kwh": round(self.guest_kwh(), 3)}
        past, horizon = (
            [{"start": x.start, "pv_w": x.pv_w, "load_w": x.load_w,
              "surplus_w": x.surplus_w} for x in slots[:144]]
            for slots in (self.controller.past, self.controller.slots))
        data = {
            "now": now, "charge_point": self.charge_point, "mode": self.mode,
            "timezone": str(self.tz), "vehicles": list(self.vehicles.values()),
            "vehicle_id": self.vehicle_id, "guest": guest,
            "guest_profiles": list(self.guest_profiles.values()),
            "plans": list(self.plans.values()), "override": self.override,
            "manual": self.manual,
            "continuous": "once" if self.continuous_once
            else "always" if self.continuous else "off",
            "flow": self.flow(now), "session": session, "energy": self.energy.view(),
            "soc": self.soc,
            "soc_estimate": None if self.planning_soc is None
            else round(self.planning_soc, 1),
            "soc_limit": self.soc_limit(self.snapshot), "below_min": self.below_min,
            "car_limit": number(self.snapshot.vehicle_limit_soc),
            "decision": self.decision, "timers": running_timers(self, now),
            "limit_forecast": self.controller.limit_forecast(self, now),
            "measured": self.snapshot,
            "release": self.release, "phase": self.fsm,
            "settings": self.settings.as_dict(),
            "forecast": {
                "pv_problem": self.forecast_problem, "load_problem": self.load_problem,
                "pv_source": self.pv_forecast.source if self.pv_forecast else None,
                "pv_issued": self.pv_forecast.issued if self.pv_forecast else None,
                "load_source": self.load_forecast.source if self.load_forecast else None,
                "load_issued": self.load_forecast.issued if self.load_forecast else None,
                "uncertainty_pct": round(
                    100 * self.errors.uncertainty(self.settings.uncertainty_pct), 1),
                "learned_hours": len(self.errors.errors), "slots": horizon,
                "past": past,
            },
            "journal": self.pipeline.journal[-100:],
        }
        return jsonable(data)

    def dump(self) -> dict[str, Any]:
        return jsonable({
            "mode": self.mode, "vehicles": list(self.vehicles.values()),
            "vehicle_id": self.vehicle_id, "plans": list(self.plans.values()),
            "guest": self.guest, "guest_profiles": self.guest_profiles,
            "override": self.override, "manual": self.manual,
            "session": self.session, "meter": self.meter, "energy": self.energy,
            "continuous_once": self.continuous_once,
            "forecast_errors": self.errors.errors, "phase": self.fsm,
            "settings": self.settings.as_dict(), "journal": self.pipeline.journal,
            "soc": self.soc, "soc_meter": self.soc_meter,
        })

    def load(self, data: dict[str, Any], now: datetime) -> None:
        self.settings = Settings(data.get("settings"))
        self.mode = Mode(data.get("mode", "off"))
        self.vehicles = {
            v["id"]: from_dict(VehicleProfile, v) for v in data.get("vehicles", [])}
        self.plans = {
            p["id"]: from_dict(ChargePlan, p) for p in data.get("plans", [])
            if p["vehicle_id"] in self.vehicles}
        self.guest_profiles = data.get("guest_profiles") or {}
        self.vehicle_id = data.get("vehicle_id")
        if self.vehicle_id not in self.vehicles:
            self.vehicle_id = next(iter(self.vehicles), None)
        for key, cls in (
            ("guest", GuestSession), ("override", Override), ("session", ChargeSession),
            ("manual", Manual),
        ):
            setattr(self, key, from_dict(cls, data[key]) if data.get(key) else None)
        self.end_manual()  # after a restart charging is stopped, not continued
        self.continuous_once = bool(data.get("continuous_once"))
        if data.get("meter"):
            self.meter = from_dict(EnergyMeter, data["meter"])
        if data.get("energy"):
            self.energy = from_dict(EnergySplit, data["energy"])
        self.errors.errors = list(data.get("forecast_errors", []))
        self.soc, self.soc_meter = data.get("soc"), data.get("soc_meter", 0.0)
        self.pipeline.load_journal(data.get("journal", []))
        if data.get("phase"):
            self.fsm.load(data["phase"])
            self.fsm.restore_after_restart(now)


async def run_cycle(
    engine: Engine, now: datetime, snap: Snapshot, release: Release, sink: CommandSink
) -> list[CommandRecord]:
    """The one and only path from measurement to command."""
    records = engine.step(now, snap, release)
    for record in records:
        result = await sink.send(record)
        engine.pipeline.dispatched(record, result, now, engine.settings)
    return records
