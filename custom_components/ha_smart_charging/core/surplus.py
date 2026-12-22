"""PV surplus regulation based on signed grid power."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from .validation import ChargerCapabilities


def available_surplus(wallbox_w: float, grid_w: float, reserve_w: float) -> float:
    """PV power usable for charging: P_wallbox - P_grid - P_reserve."""
    return wallbox_w - grid_w - reserve_w


def pv_current(
    surplus_w: float, share: float, w_per_a: float, cap: ChargerCapabilities
) -> float | None:
    """Current satisfying the minimum PV share (0..1), None when impossible.

    Without any surplus there is no PV charging, even at a share of 0.
    Grid power only bridges up to the next raster step (or the minimum current)
    and never beyond what the PV share allows.
    """
    p_min = cap.min_a * w_per_a
    if not cap.valid or surplus_w <= 0 or surplus_w < share * p_min - 1e-6:
        return None
    amps = cap.floor(surplus_w / w_per_a) or cap.min_a
    following = cap.floor(amps + cap.step_a)
    if (
        share < 1
        and following is not None
        and following > amps
        and amps * w_per_a < surplus_w
        and surplus_w >= share * following * w_per_a
    ):
        amps = following
    return amps


@dataclass(slots=True)
class SurplusRegulator:
    """Smoothing plus start/stop hysteresis."""

    running: bool = False
    smoothed_w: float | None = None
    last: datetime | None = None
    start_since: datetime | None = None
    stop_since: datetime | None = None

    def smooth(self, raw_w: float, now: datetime, tau_s: float) -> float:
        if self.smoothed_w is None or self.last is None or tau_s <= 0:
            self.smoothed_w = raw_w
        else:
            dt = max(0.0, (now - self.last).total_seconds())
            alpha = 1 - math.exp(-dt / tau_s)
            self.smoothed_w += alpha * (raw_w - self.smoothed_w)
        self.last = now
        return self.smoothed_w

    def update(
        self,
        now: datetime,
        amps: float | None,
        min_a: float,
        start_delay_s: float,
        stop_delay_s: float,
    ) -> float | None:
        """Return the current to use or None for 'paused'."""
        if amps is not None:
            self.stop_since = None
            if not self.running:
                self.start_since = self.start_since or now
                if (now - self.start_since).total_seconds() < start_delay_s:
                    return None
                self.running = True
            self.start_since = None
            return amps
        self.start_since = None
        if not self.running:
            return None
        self.stop_since = self.stop_since or now
        if (now - self.stop_since).total_seconds() < stop_delay_s:
            return min_a
        self.running = False
        self.stop_since = None
        return None
