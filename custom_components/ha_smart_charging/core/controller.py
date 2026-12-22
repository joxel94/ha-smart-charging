"""Decision logic of one charge point. Pure and deterministic."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from .endtime import EndTimeRegulator
from .forecast import SurplusSlot, surplus_slots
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
from .planner import compute_plan
from .surplus import SurplusRegulator, available_surplus, pv_current
from .validation import ChargerCapabilities, flag, number

if TYPE_CHECKING:
    from .engine import Engine

GRID_BLOCK = timedelta(minutes=2)
MIN_PHASE_GAIN_KWH = 0.2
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
    grid_block_until: datetime | None = None
    limit_latched: bool = False
    initialised: bool = False
    slots: list[SurplusSlot] = field(default_factory=list)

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
        self._phase_strategy(eng, release, d, cap, vehicle_phases, surplus, now)
        if d.enable and d.current_a is not None:
            d.target_power_w = round(d.current_a * w_per_a)
            if surplus is not None:
                d.allowed_grid_w = round(max(0.0, d.target_power_w - surplus))
        return d, cap

    # -- forecast and plan ------------------------------------------------

    def _forecast(self, eng: Engine, now: datetime) -> None:
        s = eng.settings
        deadlines = [r.deadline for r in eng.plan_requests(now)]
        until = max([now + LOCAL_HORIZON, *deadlines])
        self.slots = surplus_slots(
            now, until,
            eng.pv_forecast if eng.forecast_ok else None,
            eng.load_forecast if eng.load_ok else None,
            s.base_load_w, eng.errors.uncertainty(s.uncertainty_pct),
        )

    def _plan(
        self, eng: Engine, snap: Snapshot, release: Release, d: ControlDecision,
        now: datetime,
    ) -> PlanResult | None:
        s = eng.settings
        vehicle_phases, vehicle_a, vehicle_w = eng.vehicle_limits()
        phases = d.charge_phases
        if release.phase:
            if s.phase_mode != "auto":
                phases = min(int(s.phase_mode), vehicle_phases)
            elif vehicle_phases >= 2:
                phases = vehicle_phases
        w_per_a = float(s.voltage_v) * phases
        cap = ChargerCapabilities.build(
            s, snap, _vehicle_amps(vehicle_a, vehicle_w, w_per_a))
        if s.auto_pv_share and eng.forecast_ok:
            d.pv_share_source = "auto"
            d.pv_share_pct = self._share_without_plan(cap, w_per_a)
        if not cap.valid:
            return None
        plan_a = cap.floor(cap.max_a - s.plan_current_reserve_a) or cap.min_a
        best: PlanResult | None = None
        for request in eng.plan_requests(now):
            if request.problem:
                result = PlanResult(
                    request.id, PlanStatus(request.problem), request.deadline,
                    request.deadline - timedelta(minutes=s.deadline_buffer_min),
                    request.target_soc, request.target_kwh,
                )
            else:
                share = 1.0
                if s.auto_pv_share and eng.forecast_ok:
                    full = self._compute(eng, request, now, 1.0, w_per_a, cap,
                                         plan_a, vehicle_w, phases)
                    if full.grid_kwh > 0.05 and full.need_kwh > 0:
                        # not enough sun for the target: also use weak sunshine
                        ratio = 100 * full.pv_kwh / full.need_kwh
                        share = max(50, min(100, round(ratio / 5) * 5)) / 100
                else:
                    share = d.pv_share_pct / 100
                result = self._compute(eng, request, now, share, w_per_a, cap,
                                       plan_a, vehicle_w, phases)
                if s.auto_pv_share and eng.forecast_ok:
                    result.uncertainty_pct = round(
                        100 * eng.errors.uncertainty(s.uncertainty_pct), 1)
                    request.share = share
                if result.achievable_kwh is not None and request.target_soc is not None:
                    gain = result.achievable_kwh / request.kwh_per_pct
                    result.achievable_soc = round((eng.planning_soc or 0) + gain, 1)
            if best is None or _urgency(result) < _urgency(best):
                best = result
                if request.share is not None:
                    d.pv_share_pct = request.share * 100
        return best

    def _compute(
        self, eng: Engine, request: Any, now: datetime, share: float, w_per_a: float,
        cap: ChargerCapabilities, plan_a: float, vehicle_w: float, phases: int,
    ) -> PlanResult:
        s = eng.settings
        result = compute_plan(
            plan_id=request.id, now=now, deadline=request.deadline,
            need_kwh=request.need_kwh, slots=self.slots, share=share, w_per_a=w_per_a,
            cap=cap, plan_a=plan_a, max_power_w=vehicle_w,
            buffer=timedelta(minutes=s.deadline_buffer_min), phases=phases,
        )
        result.target_soc, result.target_kwh = request.target_soc, request.target_kwh
        result.forecast_used = eng.forecast_ok
        result.uncertainty_pct = round(100 * eng.errors.uncertainty(s.uncertainty_pct), 1)
        return result

    def _share_without_plan(self, cap: ChargerCapabilities, w_per_a: float) -> float:
        """Full PV if the forecast allows it, else down to 50 % on weak days."""
        day = self.slots[:96]
        best = max((slot.surplus_w for slot in day), default=0.0)
        ratio = 100 * best / (cap.min_a * w_per_a)
        return float(max(50, min(100, int(ratio / 5) * 5)))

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
        if d.mode is Mode.OFF:
            return halt("off", "user")
        if eng.is_connected(snap) is not True:
            return halt("no_vehicle", "vehicle", "wait_vehicle")
        if not cap.valid:
            return halt("current_range_invalid", "raster")
        if reason := eng.guest_finished(now):
            return halt(reason, "vehicle")
        if self._limit_reached(eng, snap):
            return halt("limit_reached", "vehicle")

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
        candidate = None
        if surplus is not None:
            candidate = pv_current(surplus, share, w_per_a, cap)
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

    # -- phases -----------------------------------------------------------

    def _phase_strategy(
        self, eng: Engine, release: Release, d: ControlDecision,
        cap: ChargerCapabilities, vehicle_phases: int, surplus: float | None,
        now: datetime,
    ) -> None:
        s = eng.settings
        if s.phase_mode != "auto":
            d.phases_target = int(s.phase_mode)
            if d.phases_target != d.phases_active and not release.phase:
                d.warnings.append("phase_switch_locked")
            return
        if not release.phase:
            return
        want_grid = d.enable and d.reason in ("plan_grid", "plan_grid_max", "fast",
                                              "override")
        volt, share = float(s.voltage_v), d.pv_share_pct / 100
        p1_min, p1_max = cap.min_a * volt, cap.max_a * volt
        p3_min = p1_min * max(vehicle_phases, 1)
        up = down = False
        if d.phases_active == 1 and vehicle_phases >= 2:
            if want_grid:
                d.phases_target = 3
                return
            enough = surplus is not None and surplus >= max(share, 0.01) * p3_min
            up = enough and surplus is not None and surplus > p1_max * 1.05 and (
                self._phase_gain(eng, p1_max) >= MIN_PHASE_GAIN_KWH)
        elif d.phases_active == 3 and not want_grid:
            down = vehicle_phases == 1 or (
                surplus is not None
                and surplus < share * p3_min
                and surplus >= share * p1_min
            )
        self.up_since = (self.up_since or now) if up else None
        self.down_since = (self.down_since or now) if down else None
        for since, delay, target in (
            (self.up_since, s.phase_up_delay_s, 3),
            (self.down_since, s.phase_down_delay_s, 1),
        ):
            if since is None:
                continue
            at = since + timedelta(seconds=delay)
            if eng.fsm.last_switch:
                at = max(at, eng.fsm.last_switch
                         + timedelta(seconds=s.phase_min_interval_s))
            if now >= at:
                d.phases_target = target
            else:
                d.params["phase_change_at"] = at
                d.params["phase_change_to"] = target

    def _phase_gain(self, eng: Engine, p1_max: float) -> float:
        """Extra PV energy of 3P within the next hour according to forecast."""
        if not eng.forecast_ok:
            return MIN_PHASE_GAIN_KWH  # measured surplus alone decides
        return sum(
            max(0.0, slot.surplus_w - p1_max)
            * (slot.end - slot.start).total_seconds() / 3_600_000
            for slot in self.slots[:4]
        )


def _urgency(plan: PlanResult) -> tuple[int, datetime]:
    if plan.status is PlanStatus.REACHED:
        return (2, plan.deadline)
    if plan.status in (PlanStatus.NO_SOC, PlanStatus.NO_ENERGY_METER):
        return (1, plan.deadline)
    return (0, plan.grid_start or plan.deadline)
