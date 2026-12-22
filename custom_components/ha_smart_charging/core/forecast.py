"""Forecast series: parsing, resampling, quality and usable surplus."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, tzinfo
from itertools import pairwise
from typing import Any

from .validation import finite, to_kwh, to_watts

SLOT = timedelta(minutes=15)
_TIME_KEYS = (
    "start", "datetime", "period_start", "time", "timestamp", "from", "date", "ds",
)
_VALUE_KEYS = (
    "value", "power", "watts", "w", "pv_estimate", "load", "consumption", "energy",
    "wh", "kwh", "mean", "prediction", "yhat",
)
_LIST_KEYS = ("forecast", "forecasts", "predictions", "values", "data", "series")


@dataclass(slots=True)
class ForecastSeries:
    """Average power per interval, all timestamps UTC and sorted."""

    points: list[tuple[datetime, datetime, float]] = field(default_factory=list)
    issued: datetime | None = None
    source: str = ""

    def usable(self, now: datetime, max_age_h: float) -> bool:
        return self.problem(now, max_age_h) is None

    def problem(self, now: datetime, max_age_h: float) -> str | None:
        if not self.points:
            return "forecast_missing"
        if self.issued is None or now - self.issued > timedelta(hours=max_age_h):
            return "forecast_stale"
        if self.points[-1][1] <= now:
            return "forecast_expired"
        return None

    def average(self, start: datetime, end: datetime) -> float | None:
        """Mean power in the window, None unless it is covered at least 90 %."""
        total = covered = 0.0
        for a, b, watts in self.points:
            if b <= start:
                continue
            if a >= end:
                break
            overlap = (min(b, end) - max(a, start)).total_seconds()
            total += watts * overlap
            covered += overlap
        if covered < 0.9 * (end - start).total_seconds():
            return None
        return total / covered


def _parse_time(value: Any, tz: tzinfo) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(value / 1000 if value > 1e11 else value, UTC)
    else:
        try:
            parsed = datetime.fromisoformat(str(value))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    return parsed.astimezone(UTC)


def build_series(
    pairs: Iterable[tuple[Any, Any]],
    unit: str,
    tz: tzinfo,
    issued: datetime | None,
    source: str,
) -> ForecastSeries:
    """Create a series from (interval start, value) pairs.

    Power units are averages; energy units are energy per interval. The interval
    length follows from the next timestamp but is limited to one hour, so gaps
    stay gaps instead of being stretched.
    """
    clean: dict[datetime, float] = {}
    for raw_time, raw_value in pairs:
        start, value = _parse_time(raw_time, tz), finite(raw_value)
        if start is not None and value is not None:
            clean[start] = max(0.0, value)
    starts = sorted(clean)
    typical = min(
        (b - a for a, b in pairwise(starts)),
        default=timedelta(hours=1),
    )
    typical = min(typical, timedelta(hours=1))
    points = []
    for index, start in enumerate(starts):
        length = starts[index + 1] - start if index + 1 < len(starts) else typical
        length = min(length, timedelta(hours=1))
        if unit in ("W", "kW", "MW"):
            watts = to_watts(clean[start], unit)
        else:
            watts = to_kwh(clean[start], unit) * 1000 / (length.total_seconds() / 3600)
        points.append((start, start + length, watts))
    return ForecastSeries(points, issued, source)


def parse_series(
    data: Any, unit: str, tz: tzinfo, issued: datetime | None, source: str
) -> ForecastSeries:
    """Parse common shapes: {iso: value}, [{start, value}], [[iso, value]]."""
    if isinstance(data, dict):
        for key in _LIST_KEYS:
            if isinstance(data.get(key), (list, dict)):
                return parse_series(data[key], unit, tz, issued, source)
        return build_series(data.items(), unit, tz, issued, source)
    pairs: list[tuple[Any, Any]] = []
    for item in data if isinstance(data, list) else []:
        if isinstance(item, dict):
            when = next((item[k] for k in _TIME_KEYS if k in item), None)
            value = next((item[k] for k in _VALUE_KEYS if k in item), None)
            pairs.append((when, value))
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            pairs.append((item[0], item[1]))
    return build_series(pairs, unit, tz, issued, source)


def add_series(series: list[ForecastSeries]) -> ForecastSeries:
    """Sum several PV planes. Slots missing in one plane count as zero there."""
    series = [s for s in series if s.points]
    if len(series) <= 1:
        return series[0] if series else ForecastSeries()
    edges = sorted({t for s in series for a, b, _ in s.points for t in (a, b)})
    points = []
    for start, end in pairwise(edges):
        values = [v for s in series if (v := s.average(start, end)) is not None]
        if values:
            points.append((start, end, sum(values)))
    issued = [s.issued for s in series]
    return ForecastSeries(
        points,
        None if None in issued else min(i for i in issued if i),
        "+".join(s.source for s in series),
    )


@dataclass(slots=True)
class SurplusSlot:
    start: datetime
    end: datetime
    pv_w: float | None
    load_w: float
    surplus_w: float
    net_w: float | None = None  # surplus before clipping, None without PV forecast


def surplus_slots(
    now: datetime,
    until: datetime,
    pv: ForecastSeries | None,
    load: ForecastSeries | None,
    base_load_w: float,
    uncertainty: float,
) -> list[SurplusSlot]:
    """Usable surplus per slot: max(0, PV - load - safety margin).

    Missing PV slots count as zero PV, missing load slots as base load.
    """
    slots: list[SurplusSlot] = []
    epoch = int(now.timestamp()) // 900 * 900
    edge = datetime.fromtimestamp(epoch, UTC) + SLOT
    start = now
    while start < until:
        end = min(edge, until)
        pv_w = pv.average(start, end) if pv else None
        load_w = load.average(start, end) if load else None
        house = base_load_w if load_w is None else load_w
        net = None if pv_w is None else pv_w * (1 - uncertainty) - house
        slots.append(SurplusSlot(start, end, pv_w, house, max(0.0, net or 0.0), net))
        start, edge = end, edge + SLOT
    return slots


@dataclass(slots=True)
class ErrorTracker:
    """Learns the PV overestimation from hourly forecast/actual comparison."""

    hour: datetime | None = None
    samples: list[float] = field(default_factory=list)
    errors: list[float] = field(default_factory=list)

    def update(
        self, now: datetime, actual_w: float | None, pv: ForecastSeries | None
    ) -> None:
        hour = now.replace(minute=0, second=0, microsecond=0)
        if self.hour is not None and hour != self.hour:
            if pv and len(self.samples) >= 30 and hour > self.hour:
                expected = pv.average(self.hour, self.hour + timedelta(hours=1))
                if expected and expected > 200:
                    actual = sum(self.samples) / len(self.samples)
                    self.errors.append(max(0.0, (expected - actual) / expected))
                    del self.errors[:-48]
            self.samples = []
        self.hour = hour
        if actual_w is not None:
            self.samples.append(actual_w)

    def uncertainty(self, configured_pct: float) -> float:
        """Share 0..0.8: configured minimum or the learned mean shortfall."""
        learned = sum(self.errors) / len(self.errors) if len(self.errors) >= 5 else 0.0
        return min(0.8, max(configured_pct / 100, learned))
