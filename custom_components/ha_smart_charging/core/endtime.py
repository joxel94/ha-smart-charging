"""Discrete two-level end time regulator for necessary grid charging."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .settings import Settings


@dataclass(slots=True)
class EndTimeRegulator:
    """Switches between planning current and maximum current, never phases."""

    high: bool = False
    last_change: datetime | None = None
    changes: list[datetime] = field(default_factory=list)
    last_eval: datetime | None = None
    smoothed_w: float | None = None
    last_sample: datetime | None = None
    predicted_end: datetime | None = None
    escalated: bool = False

    def observe(self, now: datetime, power_w: float | None, tau_min: float) -> None:
        """Feed the measured charging power into the smoothing filter."""
        if power_w is None or power_w < 500:
            return
        if self.smoothed_w is None or self.last_sample is None or tau_min <= 0:
            self.smoothed_w = power_w
        else:
            dt = max(0.0, (now - self.last_sample).total_seconds())
            self.smoothed_w += (1 - math.exp(-dt / (tau_min * 60))) * (
                power_w - self.smoothed_w
            )
        self.last_sample = now

    def update(
        self,
        now: datetime,
        need_kwh: float,
        nominal_w: float,
        soft_end: datetime,
        deadline: datetime,
        settings: Settings,
    ) -> bool:
        """Return True when the maximum level shall be used."""
        if self.last_eval and (now - self.last_eval).total_seconds() < 60:
            return self.high
        self.last_eval = now
        power = self.smoothed_w or nominal_w
        if power <= 0:
            return self.high
        self.predicted_end = now + timedelta(hours=need_kwh * 1000 / power)
        band = timedelta(minutes=settings.endtime_band_min)
        self.escalated = self.predicted_end > deadline
        if self.escalated:
            # the real departure is at risk: hold time and rate limit do not apply
            if not self.high:
                self._change(now, True)
            return self.high
        want = self.high
        if self.predicted_end > soft_end + band:
            want = True
        elif self.predicted_end < soft_end - band:
            want = False
        if want != self.high and self._may_change(now, settings):
            self._change(now, want)
        return self.high

    def _may_change(self, now: datetime, settings: Settings) -> bool:
        hold = timedelta(minutes=settings.endtime_hold_min)
        if self.last_change and now - self.last_change < hold:
            return False
        self.changes = [t for t in self.changes if now - t < timedelta(hours=1)]
        return len(self.changes) < settings.endtime_max_changes_h

    def _change(self, now: datetime, high: bool) -> None:
        self.high = high
        self.last_change = now
        self.changes.append(now)
