"""Charge planning: PV windows first, grid energy as late as possible."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .forecast import SurplusSlot
from .models import ChargePlan, PlanResult, PlanSlot, PlanStatus
from .surplus import pv_current
from .validation import ChargerCapabilities

MIN_PV_RUN = timedelta(minutes=30)


def ac_energy_kwh(
    target_soc: float, soc: float, capacity_kwh: float, efficiency: float
) -> float:
    return max(0.0, target_soc - soc) / 100 * capacity_kwh / efficiency


def local_to_utc(day: date, clock: str, tz: ZoneInfo) -> datetime:
    """Local wall time to UTC; times skipped by DST move forward."""
    hour, minute = (int(part) for part in clock.split(":")[:2])
    return datetime.combine(day, time(hour, minute), tz).astimezone(UTC)


def next_deadline(plan: ChargePlan, now: datetime, tz: ZoneInfo) -> datetime | None:
    """Next departure strictly after ``now`` or None."""
    if not plan.enabled:
        return None
    if plan.weekdays:
        today = now.astimezone(tz).date()
        for offset in range(8):
            day = today + timedelta(days=offset)
            if day.weekday() in plan.weekdays:
                deadline = local_to_utc(day, plan.time, tz)
                if deadline > now:
                    return deadline
        return None
    if not plan.date:
        return None
    deadline = local_to_utc(date.fromisoformat(plan.date), plan.time, tz)
    return deadline if deadline > now else None


def _pv_powers(
    slots: list[SurplusSlot],
    share: float,
    w_per_a: float,
    cap: ChargerCapabilities,
    limit_w: float,
) -> list[float]:
    """Charging power per slot in PV operation; too short windows are dropped."""
    powers = []
    for slot in slots:
        # share 0 would allow unconditional grid charging; do not plan with that
        amps = (
            pv_current(slot.surplus_w, max(share, 0.01), w_per_a, cap)
            if slot.surplus_w > 0
            else None
        )
        powers.append(0.0 if amps is None else min(amps * w_per_a, limit_w))
    index = 0
    while index < len(powers):
        if not powers[index]:
            index += 1
            continue
        stop = index
        while stop < len(powers) and powers[stop]:
            stop += 1
        too_short = slots[stop - 1].end - slots[index].start < MIN_PV_RUN
        if too_short and index > 0:  # a window running right now is kept
            powers[index:stop] = [0.0] * (stop - index)
        index = stop
    return powers


def _hours(delta: timedelta) -> float:
    return delta.total_seconds() / 3600


def compute_plan(
    *,
    plan_id: str,
    now: datetime,
    deadline: datetime,
    need_kwh: float,
    slots: list[SurplusSlot],
    share: float,
    w_per_a: float,
    cap: ChargerCapabilities,
    plan_a: float,
    max_power_w: float,
    buffer: timedelta,
    phases: int,
) -> PlanResult:
    """Plan ``need_kwh`` (AC side) until the deadline.

    The grid block is contiguous and ends at the soft end time, so the latest
    start is where PV energy before it plus the block covers the need.
    """
    soft_end = max(now, deadline - buffer)
    p_plan = min(plan_a * w_per_a, max_power_w)
    p_max = min(cap.max_a * w_per_a, max_power_w)
    result = PlanResult(
        plan_id, PlanStatus.ON_TRACK, deadline, soft_end,
        need_kwh=round(need_kwh, 3), plan_current_a=plan_a, max_current_a=cap.max_a,
        phases=phases,
    )
    slots = [s for s in slots if s.start < deadline]
    powers = _pv_powers(slots, share, w_per_a, cap, p_plan)

    if need_kwh <= 0.01:
        result.status = PlanStatus.REACHED
        result.need_kwh = 0.0
        result.finish = now
        result.slots = [
            PlanSlot(s.start, s.pv_w, s.load_w, s.surplus_w, 0.0, "idle")
            for s in slots
        ]
        return result

    def pv_until(end: datetime) -> float:
        total = 0.0
        for slot, power in zip(slots, powers, strict=True):
            if slot.start >= end:
                break
            total += power * _hours(min(slot.end, end) - slot.start) / 1000
        return total

    grid_start: datetime | None = None
    if pv_until(soft_end) < need_kwh:
        grid_start = now
        # walk backwards; coverage grows monotonically as p_plan >= PV power
        for slot, power in zip(reversed(slots), reversed(powers), strict=True):
            if slot.start >= soft_end:
                continue
            covered = pv_until(slot.start) + p_plan * _hours(soft_end - slot.start) / 1000
            if covered >= need_kwh:
                gain = p_plan - power
                late = covered - need_kwh
                shift = timedelta(hours=late * 1000 / gain) if gain > 0 else timedelta()
                grid_start = min(slot.start + shift, slot.end, soft_end)
                break

    grid_w = p_plan
    if grid_start == now and p_plan * _hours(deadline - now) / 1000 < need_kwh:
        grid_w = p_max
        possible = p_max * _hours(deadline - now) / 1000
        result.status = (
            PlanStatus.AT_RISK if possible >= need_kwh else PlanStatus.UNREACHABLE
        )
        result.achievable_kwh = round(min(possible, need_kwh), 2)

    result.grid_start = grid_start
    _timeline(result, slots, powers, need_kwh, grid_start, grid_w)
    return result


def _timeline(
    result: PlanResult,
    slots: list[SurplusSlot],
    powers: list[float],
    need_kwh: float,
    grid_start: datetime | None,
    grid_w: float,
) -> None:
    """Fill slots, expected finish and the PV/grid energy split."""
    remaining = need_kwh
    pv_kwh = 0.0
    for slot, pv_power in zip(slots, powers, strict=True):
        length = _hours(slot.end - slot.start)
        split = min(max(grid_start or slot.end, slot.start), slot.end)
        energy = 0.0
        for begin, end, power in (
            (slot.start, split, pv_power), (split, slot.end, grid_w),
        ):
            part = power * _hours(end - begin) / 1000
            if part <= 0 or remaining <= 0:
                continue
            used = min(part, remaining)
            if used >= remaining - 1e-9 and result.finish is None:
                result.finish = begin + (end - begin) * (used / part)
            remaining -= used
            energy += used
            solar = min(power, slot.surplus_w) / power
            pv_kwh += used * solar
        kind = "idle" if energy <= 0 else ("grid" if split < slot.end else "pv")
        planned = energy * 1000 / length if length else 0.0
        result.slots.append(
            PlanSlot(slot.start, slot.pv_w, slot.load_w, slot.surplus_w, planned, kind)
        )
    result.pv_kwh = round(pv_kwh, 2)
    result.grid_kwh = round(need_kwh - max(0.0, remaining) - pv_kwh, 2)
