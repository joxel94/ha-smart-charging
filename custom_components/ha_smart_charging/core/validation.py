"""Value validation, unit normalisation and the current raster."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from .models import Reading, Snapshot
from .settings import Settings

_POWER = {"W": 1.0, "kW": 1000.0, "MW": 1_000_000.0}
_ENERGY = {"Wh": 0.001, "kWh": 1.0, "MWh": 1000.0}
_EPS = 1e-6


def to_watts(value: float, unit: str | None) -> float:
    if unit not in _POWER:
        raise ValueError(f"unsupported power unit: {unit}")
    return value * _POWER[unit]


def to_kwh(value: float, unit: str | None) -> float:
    if unit not in _ENERGY:
        raise ValueError(f"unsupported energy unit: {unit}")
    return value * _ENERGY[unit]


def finite(value: Any) -> float | None:
    """Return a finite float or None. Booleans are not numbers."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def is_stale(reading: Reading, now: datetime, max_age_s: float) -> bool:
    if reading.updated is None:
        return True
    age = (now - reading.updated).total_seconds()
    # a timestamp clearly in the future is as untrustworthy as an old one
    return age > max_age_s or age < -max_age_s


def number(
    reading: Reading, now: datetime | None = None, max_age_s: float | None = None
) -> float | None:
    """Numeric value if present, finite and (optionally) fresh."""
    if reading.error is not None:
        return None
    if now is not None and max_age_s is not None and is_stale(reading, now, max_age_s):
        return None
    return finite(reading.value)


def flag(reading: Reading) -> bool | None:
    return reading.value if reading.error is None and isinstance(
        reading.value, bool
    ) else None


@dataclass(slots=True)
class ChargerCapabilities:
    """Effective current raster ``min + n * step``, never above ``max``."""

    min_a: float
    max_a: float
    step_a: float
    valid: bool = True

    @classmethod
    def build(
        cls, settings: Settings, snap: Snapshot, vehicle_max_a: float | None = None
    ) -> ChargerCapabilities:
        lo, hi = float(settings.min_current_a), float(settings.max_current_a)
        step = float(settings.current_step_a)
        if snap.hw_max_current_a is not None:
            hi = min(hi, snap.hw_max_current_a)
        if snap.hw_current_step_a and not _is_multiple(step, snap.hw_current_step_a):
            step = snap.hw_current_step_a
        if snap.hw_min_current_a is not None:
            # the hardware raster starts at its own minimum: shift ours onto it
            hw_step = snap.hw_current_step_a or step
            n = math.ceil((lo - snap.hw_min_current_a) / hw_step - _EPS)
            lo = snap.hw_min_current_a + max(0, n) * hw_step
        if vehicle_max_a is not None:
            hi = min(hi, vehicle_max_a)
        if hi + _EPS < lo:
            return cls(lo, hi, step, valid=False)
        hi = lo + math.floor((hi - lo) / step + _EPS) * step
        return cls(round(lo, 3), round(hi, 3), step)

    def floor(self, amps: float) -> float | None:
        """Largest raster value <= amps, None below the minimum."""
        if not self.valid or amps + _EPS < self.min_a:
            return None
        n = math.floor((min(amps, self.max_a) - self.min_a) / self.step_a + _EPS)
        return round(self.min_a + n * self.step_a, 3)

    def is_valid(self, amps: float) -> bool:
        return self.valid and (value := self.floor(amps)) is not None and (
            abs(value - amps) < 1e-3
        )


def _is_multiple(value: float, base: float) -> bool:
    return value >= base and abs(value / base - round(value / base)) < 1e-6


def seconds(value: float) -> timedelta:
    return timedelta(seconds=value)
