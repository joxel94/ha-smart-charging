"""When the charge limit will probably be reached if nothing is changed."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .forecast import SurplusSlot
from .models import PlanResult

HORIZON = timedelta(hours=72)


@dataclass(slots=True)
class LimitForecast:
    limit_soc: float
    need_kwh: float
    basis: str  # fast | continuous | smart
    at: datetime | None = None
    until: datetime | None = None  # end of the calculation
    soc_end: float | None = None  # expected then, if the limit is not reached
    pv_kwh: float = 0.0
    grid_kwh: float = 0.0
    floor_w: float = 0.0  # power without any sun
    problem: str | None = None


def forecast_limit(
    result: LimitForecast,
    slots: list[SurplusSlot],
    pv_powers: list[float],
    *,
    max_w: float,
    kwh_per_pct: float,
    soc: float,
    boost_kwh: float = 0.0,
    fast_until: datetime | None = None,
    fast_kwh: float | None = None,
    plan: PlanResult | None = None,
    plan_w: float = 0.0,
    present_w: float | None = None,
) -> LimitForecast:
    """Add up the energy slot by slot.

    First the minimum charge, then the fast charging, otherwise the sun with
    ``floor_w`` as minimum. The plan takes over at the latest moment that still
    reaches its target. ``present_w`` is the measured power for the present slot.
    """
    done, grid_window = 0.0, False
    for index, (slot, pv_w) in enumerate(zip(slots, pv_powers, strict=True)):
        begin = slot.start
        while begin < slot.end:
            end, power = slot.end, max(pv_w, result.floor_w)
            if index == 0 and present_w is not None:
                power = present_w
            fast = result.basis == "fast" and (fast_until is None or begin < fast_until)
            left: float | None = None  # energy after which the power changes
            if fast and fast_kwh is not None:
                fast, left = done < fast_kwh - 1e-6, fast_kwh - done
            if done < boost_kwh - 1e-6:
                power, left = max_w, boost_kwh - done
            elif fast:
                power = max_w
                end = min(end, fast_until) if fast_until else end
            else:
                left = None
                open_kwh = plan.need_kwh - done if plan else 0.0
                if plan and open_kwh > 1e-6 and begin < plan.deadline:
                    rest = max(0.0, (plan.soft_end - slot.end).total_seconds() / 3.6e6)
                    grid_window = grid_window or open_kwh > plan_w * rest
                    if grid_window:
                        power, left = max(power, plan_w), open_kwh
            if power <= 0:
                break
            stop = min(result.need_kwh - done, left if left else result.need_kwh)
            hours = min((end - begin).total_seconds() / 3600, stop * 1000 / power)
            energy = power * hours / 1000
            solar = energy * min(1.0, max(0.0, slot.surplus_w) / power)
            done += energy
            result.pv_kwh += solar
            result.grid_kwh += energy - solar
            begin += timedelta(hours=hours)
            if done >= result.need_kwh - 1e-6:
                result.at = begin
                break
            if hours < 1e-6:
                break
        if result.at:
            break
    result.until = slots[-1].end if slots else None
    if result.at is None:
        result.soc_end = round(soc + done / kwh_per_pct, 1)
    result.pv_kwh, result.grid_kwh = round(result.pv_kwh, 2), round(result.grid_kwh, 2)
    result.need_kwh = round(result.need_kwh, 2)
    return result
