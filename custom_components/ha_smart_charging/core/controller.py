"""Decision logic of one charge point. Pure and deterministic."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from .endtime import EndTimeRegulator
from .forecast import SurplusSlot, surplus_slots
from .limit_forecast import HORIZON, LimitForecast, forecast_limit
from .models import (
    ChargerState,
    ControlDecision,
    Mode,
    NextAction,
    PlanResult,
    PlanStatus,
    Release,
    Snapshot,
)
from .phase_fsm import feedback_phases
from .planner import (
    PlanRequest,
    ac_energy_kwh,
    compute_plan,
    fill_like_yesterday,
    pv_powers,
)
from .surplus import SurplusRegulator, available_surplus, pv_current
from .validation import ChargerCapabilities, flag, number

if TYPE_CHECKING:
    from .engine import Engine

GRID_BLOCK = timedelta(minutes=2)
MIN_PHASE_GAIN_KWH = 0.2
STABLE_MINUTES = 30
PHASE_MINUTES = 60
SHARE_INTERVAL = timedelta(minutes=5)
type Compute = Callable[[PlanRequest, float, list[SurplusSlot]], PlanResult]
FADE_MINUTES = 60
SAMPLE_MINUTES = 5
# no phase change while nothing is going to charge
IDLE_REASONS = {"off", "no_vehicle", "limit_reached", "charger_unavailable",
                "charger_fault", "safety_lockout", "current_range_invalid",
                "guest_target_reached", "guest_limit_reached", "guest_time_over"}
LOCAL_HORIZON = timedelta(hours=36)


def active_phases(snap: Snapshot, installed: int, switchable: bool) -> int:
    """Phases connected to the charger. Feedback only counts with a contactor."""
    if snap.contactor_feedback.configured or switchable:
        return feedback_phases(snap) or 1
    return installed


def _vehicle_amps(max_a: float, max_w: float, w_per_a: float) -> float:
    """Current limit; nominal power gets 1 % so that '11 kW' means 3 x 16 A."""
    return min(max_a, max_w * 1.01 / w_per_a)


def observed_phases(snap: Snapshot, min_a: float) -> int | None:
    """Phases the vehicle really uses, None when not measurable."""
    amps = [number(r) for r in (snap.current_l1, snap.current_l2, snap.current_l3)]
    if amps[0] is None or amps[1] is None or amps[2] is None or amps[0] < 0.7 * min_a:
        return None
    return sum(1 for a in amps if a is not None and a > 1.0)


@dataclass
class Controller:
    pv: SurplusRegulator = field(default_factory=SurplusRegulator)
    endtime: EndTimeRegulator = field(default_factory=EndTimeRegulator)
    grid_plan: str | None = None
    up_since: datetime | None = None
    down_since: datetime | None = None
    idle_since: datetime | None = None
    car_done: bool = False  # rested because the car itself ended charging
    grid_block_until: datetime | None = None
    limit_latched: bool = False
    auto_share: dict[str, Any] | None = None
    initialised: bool = False
    slots: list[SurplusSlot] = field(default_factory=list)
    past: list[SurplusSlot] = field(default_factory=list)  # only for the chart

    def reset(self) -> None:
        """Fresh regulator, e.g. for another vehicle. Never keeps running."""
        self.__init__()  # type: ignore[misc]
        self.initialised = True

    # ------------------------------------------------------------------

    def evaluate(
        self, eng: Engine, snap: Snapshot, release: Release, now: datetime
    ) -> tuple[ControlDecision, ChargerCapabilities]:
        s = eng.settings
        vehicle_phases, vehicle_a, vehicle_w = eng.vehicle_limits()
        active = active_phases(snap, int(s.installed_phases), release.phase)
        charging = snap.charger_state.value == ChargerState.CHARGING
        used = min(active, vehicle_phases)
        if charging and (seen := observed_phases(snap, float(s.min_current_a))):
            used = min(used, seen)
        w_per_a = float(s.voltage_v) * used
        cap = ChargerCapabilities.build(
            s, snap, _vehicle_amps(vehicle_a, vehicle_w, w_per_a))
        d = ControlDecision(
            ts=now, mode=eng.mode, vehicle_id=eng.active_id, reason="off", limit="user",
            phases_active=active, charge_phases=used, phases_target=active,
            pv_share_pct=float(s.pv_share_pct),
        )

        if not self.initialised:
            # after a restart continue a running session without interruption
            self.initialised = True
            self.pv.running = charging and flag(snap.enabled) is True

        grid = number(snap.grid_w, now, s.max_measurement_age_s)
        power = number(snap.power_w)
        if power is None or (
            charging and number(snap.power_w, now, s.max_measurement_age_s) is None
        ):
            power = 0.0 if flag(snap.enabled) is False else None
        surplus: float | None = None
        if grid is not None and power is not None:
            raw = available_surplus(power, grid, s.grid_reserve_w)
            surplus = self.pv.smooth(raw, now, s.smoothing_s)
        d.surplus_w = None if surplus is None else round(surplus, 1)
        self.endtime.observe(
            now, power if charging else None, s.endtime_smoothing_min
        )

        self._forecast(eng, now)
        d.plan = self._plan(eng, snap, release, d, now)
        if not eng.forecast_ok:
            d.warnings.append(eng.forecast_problem or "forecast_missing")

        self._decide(eng, snap, d, cap, w_per_a, surplus, grid, power, now)
        self._phase_strategy(eng, snap, release, d, surplus, now)
        if d.enable and d.current_a is not None:
            d.target_power_w = round(d.current_a * w_per_a)
            if surplus is not None:
                d.allowed_grid_w = round(max(0.0, d.target_power_w - surplus))
        return d, cap

    # -- forecast and plan ------------------------------------------------

    def _forecast(self, eng: Engine, now: datetime) -> None:
        deadlines = [r.deadline for r in eng.plan_requests(now)]
        until = max([now + LOCAL_HORIZON, *deadlines])
        self.slots = self._slots(eng, now, until)
        hour = now.replace(minute=0, second=0, microsecond=0)
        self.past = self._slots(eng, hour - timedelta(hours=1), now)

    @staticmethod
    def _slots(eng: Engine, start: datetime, until: datetime) -> list[SurplusSlot]:
        s = eng.settings
        return surplus_slots(
            start, until,
            eng.pv_forecast if eng.forecast_ok else None,
            eng.load_forecast if eng.load_ok else None,
            s.base_load_w, eng.errors.uncertainty(s.uncertainty_pct),
        )

    @staticmethod
    def _planner(
        eng: Engine, snap: Snapshot, release: Release, d: ControlDecision, now: datetime,
    ) -> Compute | None:
        """Plan calculation for the present charger, vehicle and phases."""
        s = eng.settings
        vehicle_phases, vehicle_a, vehicle_w = eng.vehicle_limits()
        phases = d.charge_phases
        if release.phase:
            if s.phase_mode != "auto":
                phases = min(int(s.phase_mode), vehicle_phases)
            elif vehicle_phases >= 2:
                phases = vehicle_phases

        def raster(count: int) -> tuple[float, ChargerCapabilities]:
            watts = float(s.voltage_v) * count
            return watts, ChargerCapabilities.build(
                s, snap, _vehicle_amps(vehicle_a, vehicle_w, watts))

        w_per_a, cap = raster(phases)
        if not cap.valid:
            return None
        # with a released contactor weak sun is charged on one phase
        both = release.phase and s.phase_mode == "auto" and vehicle_phases >= 2
        options = [raster(1), (w_per_a, cap)] if both else [(w_per_a, cap)]
        plan_a = cap.floor(cap.max_a - s.plan_current_reserve_a) or cap.min_a

        def compute(
            request: PlanRequest, share: float, slots: list[SurplusSlot]
        ) -> PlanResult:
            return compute_plan(
                plan_id=request.id, now=now, deadline=request.deadline,
                need_kwh=request.need_kwh, slots=slots, share=share, w_per_a=w_per_a,
                cap=cap, plan_a=plan_a, max_power_w=vehicle_w,
                buffer=timedelta(minutes=s.deadline_buffer_min), phases=phases,
                pv_max_kwh=request.pv_max_kwh, pv_options=options,
                reserve_w=s.grid_reserve_w, boost_kwh=eng.boost_kwh())

        return compute

    def preview(self, eng: Engine, request: PlanRequest, now: datetime) -> PlanResult:
        """Result of a plan on its own, active or not. Changes nothing."""
        s, d = eng.settings, eng.decision
        compute = d and self._planner(eng, eng.snapshot, eng.release, d, now)
        if request.problem or d is None or not compute:
            return PlanResult(
                request.id, PlanStatus(request.problem or PlanStatus.UNREACHABLE),
                request.deadline,
                request.deadline - timedelta(minutes=s.deadline_buffer_min))
        slots = self._slots(eng, now, request.deadline)
        share = d.pv_share_pct
        if s.auto_pv_share and eng.forecast_ok and request.need_kwh > 0:
            share, _ = _auto_pct(compute, request, fill_like_yesterday(slots))
        result = compute(request, share / 100, slots)
        self._complete(eng, result, request)
        return result

    @staticmethod
    def _complete(eng: Engine, result: PlanResult, request: PlanRequest) -> None:
        result.target_soc, result.target_kwh = request.target_soc, request.target_kwh
        result.forecast_used = eng.forecast_ok
        result.uncertainty_pct = round(
            100 * eng.errors.uncertainty(eng.settings.uncertainty_pct), 1)
        if result.achievable_kwh is not None and request.target_soc is not None:
            gain = result.achievable_kwh / request.kwh_per_pct
            result.achievable_soc = round((eng.planning_soc or 0) + gain, 1)

    def _plan(
        self, eng: Engine, snap: Snapshot, release: Release, d: ControlDecision,
        now: datetime,
    ) -> PlanResult | None:
        s = eng.settings
        if (compute := self._planner(eng, snap, release, d, now)) is None:
            return None
        auto = bool(s.auto_pv_share and eng.forecast_ok)
        best: PlanResult | None = None
        chosen: PlanRequest | None = None
        for request in eng.plan_requests(now):
            if request.problem:
                result = PlanResult(
                    request.id, PlanStatus(request.problem), request.deadline,
                    request.deadline - timedelta(minutes=s.deadline_buffer_min),
                )
            else:
                result = compute(
                    request, 1.0 if auto else d.pv_share_pct / 100, self.slots)
            if best is None or _urgency(result) < _urgency(best):
                best, chosen = result, request
        open_plan = chosen if best and best.need_kwh > 0 else None
        if auto and open_plan:
            self._auto_share(eng, d, open_plan, compute, now)
            best = compute(open_plan, d.pv_share_pct / 100, self.slots)
        else:
            self.auto_share = None  # without an open plan the share of the user counts
        if best and chosen:
            self._complete(eng, best, chosen)
        return best

    def _auto_share(
        self, eng: Engine, d: ControlDecision, request: PlanRequest,
        compute: Compute, now: datetime,
    ) -> None:
        """Lower the PV share until the plan needs no grid window, at most to 0."""
        forecast = eng.pv_forecast
        key = (request.id, request.target_soc, request.target_kwh, request.pv_max_kwh
               is None, request.deadline, forecast and forecast.issued)
        old = self.auto_share
        if old is None or old["key"] != key or now >= old["until"]:
            last = old["pct"] if old and old["key"][0] == request.id else None
            pct, results = _auto_pct(
                compute, request, fill_like_yesterday(self.slots), last)
            full = results[100]
            self.auto_share = old = {
                "key": key, "until": now + SHARE_INTERVAL, "pct": pct,
                "info": {
                    "enough": full.window_kwh <= 0.3,
                    "window": results[pct].window_kwh > 0.3,
                    "need_kwh": round(full.need_kwh, 1),
                    "pv_kwh": round(results[pct].pv_kwh, 1),
                    "full_pv_kwh": round(full.pv_kwh, 1),
                    "deadline": request.deadline,
                    "assumed": any(x.net_w is None and x.start < request.deadline
                                   for x in self.slots[96:]),
                },
            }
        d.pv_share_pct, d.pv_share_source = float(old["pct"]), "auto"
        d.params["auto_share"] = old["info"]

    def limit_forecast(self, eng: Engine, now: datetime) -> LimitForecast | None:
        """Expected time of the charge limit with the present mode, only shown."""
        if (d := eng.decision) is None:
            return None
        snap, release = eng.snapshot, eng.release
        s, vehicle, soc = eng.settings, eng.vehicle, eng.planning_soc
        limit = eng.soc_limit(snap)
        if (vehicle is None or eng.guest or soc is None or soc >= limit or eng.manual
                or self.limit_latched or (d.mode is Mode.OFF and not eng.override)
                or d.enable is None or eng.fsm.locked
                or snap.charger_state.value == ChargerState.FAULT
                or eng.is_connected(snap) is not True):
            return None
        vehicle_phases, vehicle_a, vehicle_w = eng.vehicle_limits()
        both = release.phase and s.phase_mode == "auto" and vehicle_phases >= 2
        fixed = d.charge_phases
        if release.phase and s.phase_mode != "auto":
            fixed = min(int(s.phase_mode), vehicle_phases)
        options = []
        for count in (1, min(3, vehicle_phases)) if both else (fixed,):
            watts = float(s.voltage_v) * count
            options.append((watts, ChargerCapabilities.build(
                s, snap, _vehicle_amps(vehicle_a, vehicle_w, watts))))
        if not all(cap.valid for _, cap in options):
            return None
        # many cars draw a little less than the current allows
        power, amps = number(snap.power_w), number(snap.set_current_a)
        charging = snap.charger_state.value == ChargerState.CHARGING
        ratio, present = 1.0, None
        if charging and power and amps and power > 500:
            ratio = min(1.05, max(0.7, power / (amps * s.voltage_v * d.charge_phases)))
            present = power
        w_per_a, cap = options[-1]
        fast = eng.override is not None or d.mode is Mode.FAST
        basis = "fast" if fast else "continuous" if eng.continuous else "smart"
        floor = min(w * c.min_a for w, c in options) if eng.continuous else 0.0
        per_pct = ac_energy_kwh(1, 0, vehicle.capacity_kwh, vehicle.efficiency)
        result = LimitForecast(
            limit, (limit - soc) * per_pct, basis, floor_w=round(floor * ratio),
            problem=None if eng.forecast_ok else "no_forecast")
        plan = d.plan if d.plan and d.plan.status in (
            PlanStatus.ON_TRACK, PlanStatus.AT_RISK, PlanStatus.UNREACHABLE) else None
        if basis == "smart" and not eng.forecast_ok and not plan and not eng.below_min:
            return result  # charging depends on the sun alone
        slots = fill_like_yesterday(self._slots(eng, now, now + HORIZON))
        sunny = pv_powers(
            slots, d.pv_share_pct / 100, options, vehicle_w, s.grid_reserve_w)
        override = eng.override
        fast_kwh = None
        if override and override.limit_kwh:
            fast_kwh = override.limit_kwh + override.start_kwh - eng.meter.total_kwh
        return forecast_limit(
            result, slots, [w * ratio for w in sunny],
            max_w=min(cap.max_a * w_per_a, vehicle_w) * ratio, kwh_per_pct=per_pct,
            soc=soc, boost_kwh=eng.boost_kwh(),
            fast_until=override.until if override else None, fast_kwh=fast_kwh,
            plan=plan, present_w=present,
            plan_w=min((plan.plan_current_a or cap.max_a) * w_per_a, vehicle_w) * ratio
            if plan else 0.0)

    # -- decision ---------------------------------------------------------

    def _decide(
        self, eng: Engine, snap: Snapshot, d: ControlDecision, cap: ChargerCapabilities,
        w_per_a: float, surplus: float | None, grid: float | None,
        power: float | None, now: datetime,
    ) -> None:
        s = eng.settings

        def stop(reason: str, limit: str, action: str = "none",
                 at: datetime | None = None) -> None:
            d.enable, d.current_a = False, None
            d.reason, d.limit, d.next_action = reason, limit, NextAction(action, at)

        def halt(reason: str, limit: str, action: str = "none",
                 at: datetime | None = None) -> None:
            """Stop that also ends the running PV/grid regulation."""
            self.pv.running = False
            self.pv.start_since = self.pv.stop_since = None
            stop(reason, limit, action, at)

        if (
            flag(snap.enabled) is None
            or number(snap.set_current_a) is None
            or snap.charger_state.error
        ):
            halt("charger_unavailable", "hardware", "wait_charger")
            d.enable = None
            return
        if eng.fsm.locked:
            return halt("safety_lockout", "safety", "acknowledge")
        if snap.charger_state.value == ChargerState.FAULT:
            return halt("charger_fault", "hardware", "wait_charger")
        if eng.manual:
            return self._manual(eng, d, cap, w_per_a, grid, power, now, halt)
        if d.mode is Mode.OFF:
            return halt("off", "user")
        if eng.is_connected(snap) is not True:
            return halt("no_vehicle", "vehicle", "wait_vehicle")
        if not cap.valid:
            return halt("current_range_invalid", "raster")
        if reason := eng.guest_finished(now):
            return halt(reason, "vehicle")
        smart = eng.override is None and d.mode is Mode.SMART
        if smart and d.plan and d.plan.target_soc is not None:
            if d.plan.target_soc > eng.car_limit(snap):
                d.warnings.append("plan_above_car_limit")
            elif d.plan.target_soc > eng.soc_limit(snap):
                d.warnings.append("plan_above_limit")
        if self._limit_reached(eng, snap):
            # above the limit only a plan with a higher target may charge
            planned = self._plan_current(eng, d, cap, w_per_a, now) if smart else None
            if planned is None:
                action = (self._plan_action(d) if smart else None) or NextAction("none")
                return halt("limit_reached", "vehicle", action.code, action.at)

        amps: float | None
        if eng.override is not None:
            amps = cap.max_a
            d.reason, d.limit = "override", "vehicle"
            d.next_action = NextAction("override_end", eng.override.until)
            if d.plan and d.plan.status is not PlanStatus.REACHED:
                d.warnings.append("override_conflicts_plan")
        elif d.mode is Mode.FAST:
            amps = cap.max_a
            d.reason, d.limit = "fast", "vehicle"
        else:
            amps = self._smart(eng, d, cap, w_per_a, surplus, now, stop)
        if amps is None:
            return
        if s.grid_limit_w > 0:
            limited = self._grid_limited(d, cap, w_per_a, grid, power, amps, now, s)
            if limited is None:
                return halt(d.reason, "grid", "grid_retry", self.grid_block_until)
            amps = limited
        d.enable, d.current_a = True, amps

    def _manual(
        self, eng: Engine, d: ControlDecision, cap: ChargerCapabilities, w_per_a: float,
        grid: float | None, power: float | None, now: datetime, halt: Any,
    ) -> None:
        """Targets of the user, within the same limits as the control."""
        m = eng.manual
        assert m is not None
        if not cap.valid:
            return halt("current_range_invalid", "raster")
        halt("manual", "user", "manual_end", m.until)
        d.params["manual"] = {
            "min_a": cap.min_a, "max_a": cap.max_a, "step_a": cap.step_a}
        if m.ending:
            return
        amps = cap.floor(m.current_a) or cap.min_a
        if m.enable and eng.settings.grid_limit_w > 0:
            limited = self._grid_limited(
                d, cap, w_per_a, grid, power, amps, now, eng.settings)
            if limited is None:
                return halt(d.reason, "grid", "grid_retry", self.grid_block_until)
            amps = limited
        # the current can also be tested without charging
        d.enable, d.current_a = m.enable, amps

    def _grid_limited(
        self, d: ControlDecision, cap: ChargerCapabilities, w_per_a: float,
        grid: float | None, power: float | None, amps: float, now: datetime, s: Any,
    ) -> float | None:
        """Respect the house connection limit; without measurement fail closed."""
        if self.grid_block_until and now < self.grid_block_until:
            d.reason = "grid_limit"
            return None
        if grid is None or power is None:
            d.reason = "grid_data_missing"
            self.grid_block_until = now + GRID_BLOCK
            return None
        allowed = cap.floor((s.grid_limit_w - grid + power) / w_per_a)
        if allowed is None:
            d.reason = "grid_limit"
            self.grid_block_until = now + GRID_BLOCK
            return None
        if allowed < amps:
            d.limit = "grid"
        return min(allowed, amps)

    def _limit_reached(self, eng: Engine, snap: Snapshot) -> bool:
        limit, soc = eng.soc_limit(snap), eng.planning_soc
        if eng.guest or soc is None or limit >= 100:
            self.limit_latched = False
        elif soc >= limit:
            self.limit_latched = True
        elif soc < limit - 2:
            self.limit_latched = False
        return self.limit_latched

    def _smart(
        self, eng: Engine, d: ControlDecision, cap: ChargerCapabilities, w_per_a: float,
        surplus: float | None, now: datetime, stop: Any,
    ) -> float | None:
        s = eng.settings
        share = d.pv_share_pct / 100
        candidate, short = None, False
        if surplus is not None and not self.limit_latched:
            candidate = pv_current(surplus, share, w_per_a, cap)
            if candidate is not None and not self.pv.running and not eng.below_min:
                # start only if the forecast expects the surplus to last
                ahead = self._outlook(surplus, s.grid_reserve_w, now, STABLE_MINUTES)
                mean = sum(ahead) / len(ahead)
                short = mean <= 0 or mean < share * cap.min_a * w_per_a - 1e-6
                if short:
                    candidate = None
        if eng.below_min:
            # like the grid window: goes on without a break only if the sun allows it
            self.pv.running = candidate is not None
            self.pv.start_since = self.pv.stop_since = None
            self._leave_grid()
            d.reason, d.limit = "min_soc", "vehicle"
            d.next_action = NextAction("min_soc")
            return cap.max_a
        pv_a = self.pv.update(now, candidate, cap.min_a, s.start_delay_s, s.stop_delay_s)

        grid_a = self._plan_current(eng, d, cap, w_per_a, now)
        if grid_a is not None:
            # continue seamlessly after the grid window only if the sun allows it
            self.pv.running = candidate is not None
            self.pv.start_since = self.pv.stop_since = None
            if candidate is not None and share >= 1 and candidate > grid_a:
                d.reason, d.limit = "pv_charging", "pv"
                return candidate
            return grid_a

        if eng.continuous and (pv_a is None or candidate is None):
            d.reason, d.limit = "continuous", "user"
            d.next_action = self._plan_action(d) or NextAction("follow_pv")
            return cap.min_a

        if pv_a is not None:
            if candidate is None:
                missing = surplus is None
                d.reason = "grid_data_missing" if missing else "pv_hold"
                d.limit = "data" if missing else "pv"
                since = self.pv.stop_since or now
                d.next_action = NextAction(
                    "stop_pv", since + timedelta(seconds=s.stop_delay_s))
                return pv_a
            bridged = surplus is not None and pv_a * w_per_a > surplus + 1
            d.reason = "pv_bridge" if bridged else "pv_charging"
            d.limit = "raster" if bridged else ("vehicle" if pv_a >= cap.max_a else "pv")
            d.next_action = self._plan_action(d) or NextAction("follow_pv")
            return pv_a

        d.params["needed_w"] = round(share * cap.min_a * w_per_a)
        if surplus is None:
            stop("grid_data_missing", "data", "wait_data")
        elif self.pv.start_since is not None:
            at = self.pv.start_since + timedelta(seconds=s.start_delay_s)
            stop("pv_wait_start", "pv", "start_pv", at)
        elif short:
            action = self._plan_action(d) or NextAction("wait_surplus")
            stop("pv_short", "pv", action.code, action.at)
        else:
            action = self._plan_action(d) or NextAction("wait_surplus")
            stop("pv_insufficient", "pv", action.code, action.at)
        return None

    @staticmethod
    def _plan_action(d: ControlDecision) -> NextAction | None:
        if d.plan and d.plan.grid_start and d.plan.status is not PlanStatus.REACHED:
            return NextAction("grid_start", d.plan.grid_start)
        return None

    def _plan_current(
        self, eng: Engine, d: ControlDecision, cap: ChargerCapabilities,
        w_per_a: float, now: datetime,
    ) -> float | None:
        """Current for necessary grid charging, None outside the window."""
        plan, s = d.plan, eng.settings
        if plan is None or plan.need_kwh <= 0 or plan.status in (
            PlanStatus.REACHED, PlanStatus.NO_SOC, PlanStatus.NO_ENERGY_METER,
        ):
            self._leave_grid()
            return None
        starts_later = plan.grid_start is None or (
            plan.grid_start > now + timedelta(minutes=30))
        if self.grid_plan == plan.plan_id and starts_later:
            self._leave_grid()
        if self.grid_plan != plan.plan_id:
            if plan.grid_start is None or now < plan.grid_start:
                return None
            self._leave_grid()
            self.grid_plan = plan.plan_id
        low = cap.floor(cap.max_a - s.plan_current_reserve_a) or cap.min_a
        high = self.endtime.update(
            now, plan.need_kwh, low * w_per_a, plan.soft_end, plan.deadline, s)
        if plan.status is not PlanStatus.ON_TRACK:
            high = True
        d.endtime = {
            "low_a": low, "high_a": cap.max_a, "level": "high" if high else "low",
            "predicted_end": self.endtime.predicted_end, "soft_end": plan.soft_end,
            "deadline": plan.deadline, "band_min": s.endtime_band_min,
            "last_change": self.endtime.last_change, "escalated": self.endtime.escalated,
        }
        d.reason = "plan_grid_max" if high else "plan_grid"
        d.limit = "plan"
        d.next_action = NextAction("plan_finish", self.endtime.predicted_end)
        return cap.max_a if high else low

    def _leave_grid(self) -> None:
        if self.grid_plan is not None:
            self.grid_plan = None
            self.endtime = EndTimeRegulator()

    # -- outlook ----------------------------------------------------------

    def _outlook(
        self, measured: float, reserve: float, now: datetime, minutes: int,
        fade: bool = False,
    ) -> list[float]:
        """Expected surplus: measured value plus the change in the forecast.

        With ``fade`` the measured deviation from the forecast loses weight over
        time, so that the forecast itself counts more the further ahead it is.
        Without forecast the measured value is assumed to stay.
        """
        nets: list[float | None] = []
        slots = iter(self.slots)
        slot = next(slots, None)
        for minute in range(0, minutes + 1, SAMPLE_MINUTES):
            at = now + timedelta(minutes=minute)
            while slot and slot.end <= at:
                slot = next(slots, None)
            net = slot.net_w if slot else None
            nets.append(None if net is None else net - reserve)
        base = nets[0]
        result = []
        for index, net in enumerate(nets):
            if base is None or net is None:
                result.append(measured)
                continue
            weight = math.exp(-index * SAMPLE_MINUTES / FADE_MINUTES) if fade else 1.0
            result.append(net + weight * (measured - base))
        return result

    # -- phases -----------------------------------------------------------

    def _phase_strategy(
        self, eng: Engine, snap: Snapshot, release: Release, d: ControlDecision,
        surplus: float | None, now: datetime,
    ) -> None:
        """Change phases only if measurement and forecast both favour it."""
        s = eng.settings
        if m := eng.manual:
            if m.phases and release.phase and not m.ending:
                d.phases_target = m.phases
            if d.phases_target != d.phases_active:
                allowed = eng.fsm.next_allowed(snap, s, resting=True)
                if allowed and now < allowed:
                    d.params["phase_change_at"] = allowed
                    d.params["phase_change_to"] = d.phases_target
            return
        if s.phase_mode != "auto":
            d.phases_target = int(s.phase_mode)
            if d.phases_target != d.phases_active:
                if release.phase:
                    self._before_start(eng, snap, d, d.phases_target, now)
                else:
                    d.warnings.append("phase_switch_locked")
            return
        if not release.phase:
            return
        # the car itself ended or paused charging although it is allowed to charge
        finished = flag(snap.enabled) is True and snap.charger_state.value in (
            ChargerState.COMPLETED, ChargerState.PAUSED_VEHICLE)
        if d.enable is not True or snap.charger_state.value == ChargerState.CHARGING:
            self.car_done = False
        rest = self._rest(eng, snap, d, finished, now)
        self.car_done = self.car_done or (rest and finished)
        if rest or finished or self.car_done:
            self.up_since = self.down_since = None
            return
        vehicle_phases, vehicle_a, vehicle_w = eng.vehicle_limits()
        want_grid = d.enable and d.reason in ("plan_grid", "plan_grid_max", "fast",
                                              "override", "min_soc")
        if want_grid:
            self.up_since = self.down_since = None
            if d.phases_active == 1 and vehicle_phases >= 2 and not self._before_start(
                eng, snap, d, 3, now
            ):
                d.phases_target = 3
            return
        if surplus is None or vehicle_phases < 2 or d.reason in IDLE_REASONS:
            self.up_since = self.down_since = None
            return

        share = d.pv_share_pct / 100
        ahead = self._outlook(surplus, s.grid_reserve_w, now, PHASE_MINUTES, fade=True)

        def benefit(phases: int) -> tuple[float, float, float]:
            """PV minus grid energy: (now in W, PV kWh, grid kWh next hour)."""
            w_per_a = float(s.voltage_v) * min(phases, vehicle_phases)
            cap = ChargerCapabilities.build(
                s, snap, _vehicle_amps(vehicle_a, vehicle_w, w_per_a))

            def split(watts: float) -> tuple[float, float]:
                amps = pv_current(watts, share, w_per_a, cap)
                if amps is None:
                    amps = cap.min_a if eng.continuous and cap.valid else 0.0
                solar = min(amps * w_per_a, max(0.0, watts))
                return solar, amps * w_per_a - solar

            pv, grid = split(surplus)
            hours = PHASE_MINUTES / 60 / len(ahead) / 1000
            parts = [split(watts) for watts in ahead]
            return (pv - grid, sum(p for p, _ in parts) * hours,
                    sum(g for _, g in parts) * hours)

        one, three = benefit(1), benefit(3)
        gain = (three[1] - three[2]) - (one[1] - one[2])
        d.params["phase_compare"] = {
            "pv1_kwh": round(one[1], 2), "grid1_kwh": round(one[2], 2),
            "pv3_kwh": round(three[1], 2), "grid3_kwh": round(three[2], 2),
        }
        up = (d.phases_active == 1 and d.enable is True and three[0] > one[0]
              and gain >= MIN_PHASE_GAIN_KWH)
        down = d.phases_active == 3 and one[0] > three[0] and gain <= -MIN_PHASE_GAIN_KWH
        if (up or down) and self._before_start(eng, snap, d, 3 if up else 1, now):
            self.up_since = self.down_since = None
            return
        self.up_since = (self.up_since or now) if up else None
        self.down_since = (self.down_since or now) if down else None
        for since, delay, target in (
            (self.up_since, s.phase_up_delay_s, 3),
            (self.down_since, s.phase_down_delay_s, 1),
        ):
            if since is None:
                continue
            at = since if eng.quick else since + timedelta(seconds=delay)
            if allowed := eng.fsm.next_allowed(snap, s, eng.quick):
                at = max(at, allowed)
            if now >= at:
                d.phases_target = target
            elif at < d.params.get("phase_change_at", at + timedelta(seconds=1)):
                d.params["phase_change_at"] = at
                d.params["phase_change_to"] = target


    @staticmethod
    def _before_start(
        eng: Engine, snap: Snapshot, d: ControlDecision, target: int, now: datetime
    ) -> bool:
        """Choose the phases before charging starts, not in between.

        A short remaining pause is waited for, otherwise the session would begin
        with the wrong phases.
        """
        if not (d.enable is True and flag(snap.enabled) is False):
            return False
        d.phases_target = target
        allowed = eng.fsm.next_allowed(snap, eng.settings, eng.quick)
        if allowed and now < allowed and eng.release.control:
            d.phases_target = d.phases_active
            d.enable, d.current_a = False, None
            d.reason, d.limit = "phase_switching", "phase"
            d.params["phase_change_at"], d.params["phase_change_to"] = allowed, target
        return True

    def _rest(
        self, eng: Engine, snap: Snapshot, d: ControlDecision, finished: bool,
        now: datetime,
    ) -> bool:
        """Back to one phase, the resting position, some time after charging."""
        s = eng.settings
        idle = d.enable is False and flag(snap.enabled) is False
        if d.phases_active == 1 or not (idle or finished):
            self.idle_since = None
            return False
        self.idle_since = self.idle_since or now
        if d.reason == "pv_wait_start":  # about to start, decided there
            return False
        at = self.idle_since + timedelta(seconds=s.phase_idle_delay_s)
        if allowed := eng.fsm.next_allowed(snap, s, resting=True):
            at = max(at, allowed)
        if now < at:
            d.params["phase_change_at"], d.params["phase_change_to"] = at, 1
            return False
        d.phases_target = 1
        d.params["phase_rest"] = True
        return True


def _auto_pct(
    compute: Compute, request: PlanRequest, slots: list[SurplusSlot],
    last: int | None = None,
) -> tuple[int, dict[int, PlanResult]]:
    """Highest PV share that needs no grid window before the departure.

    Lowering the share starts charging with weaker sun. If even 0 % needs a
    window the sun is too weak anyway, so all of it is used.
    """
    results = {pct: compute(request, pct / 100, slots) for pct in range(0, 101, 10)}
    free = [p for p, x in results.items() if x.window_kwh <= 0.05]
    # small forecast changes must not move the share up and down
    if (last in results and results[last].window_kwh <= 0.3
            and (not free or max(free) - last <= 10)):
        return last, results
    return (max(free) if free else 0), results


def _urgency(plan: PlanResult) -> tuple[int, datetime]:
    if plan.status is PlanStatus.REACHED:
        return (2, plan.deadline)
    if plan.status in (PlanStatus.NO_SOC, PlanStatus.NO_ENERGY_METER):
        return (1, plan.deadline)
    return (0, plan.grid_start or plan.deadline)
