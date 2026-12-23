"""Where the charged energy came from: PV or grid, per day, month and in total."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

GAP_S = 600.0  # after a longer gap the origin is unknown


@dataclass(slots=True)
class EnergySplit:
    """Energy of unknown origin counts as grid, so PV is never overstated.

    A session counter moves in steps. The PV share of a step is the power-weighted
    share since the step before, not the one at the moment of the step.
    """

    since: datetime | None = None
    pv_kwh: float = 0.0
    grid_kwh: float = 0.0
    day: str = ""
    day_pv_kwh: float = 0.0
    day_grid_kwh: float = 0.0
    month: str = ""
    month_pv_kwh: float = 0.0
    month_grid_kwh: float = 0.0
    seen_ws: float = 0.0
    solar_ws: float = 0.0
    share: float = 0.0

    def add(
        self, local: datetime, dt: float, gained: float, power: float | None,
        grid: float | None,
    ) -> float:
        """Count one cycle. Returns the part of ``gained`` that came from PV."""
        self.since = self.since or local
        day = local.date().isoformat()
        if day != self.day:
            self.day, self.day_pv_kwh, self.day_grid_kwh = day, 0.0, 0.0
        if day[:7] != self.month:
            self.month, self.month_pv_kwh, self.month_grid_kwh = day[:7], 0.0, 0.0
        if dt > GAP_S:
            self.seen_ws = self.solar_ws = self.share = 0.0
        elif power and power > 0 and grid is not None:
            self.seen_ws += power * dt
            self.solar_ws += min(power, max(0.0, power - max(0.0, grid))) * dt
        if gained <= 0:
            return 0.0
        if self.seen_ws > 0:
            self.share = self.solar_ws / self.seen_ws
            self.seen_ws = self.solar_ws = 0.0
        pv = gained * self.share
        self.pv_kwh += pv
        self.day_pv_kwh += pv
        self.month_pv_kwh += pv
        self.grid_kwh += gained - pv
        self.day_grid_kwh += gained - pv
        self.month_grid_kwh += gained - pv
        return pv

    def view(self) -> dict[str, Any]:
        return {
            "since": self.since,
            "day": {"pv": round(self.day_pv_kwh, 3), "grid": round(self.day_grid_kwh, 3)},
            "month": {
                "pv": round(self.month_pv_kwh, 3), "grid": round(self.month_grid_kwh, 3)},
            "total": {"pv": round(self.pv_kwh, 3), "grid": round(self.grid_kwh, 3)},
        }
