"""Settings with one single specification used by backend, UI and Test Lab."""

from __future__ import annotations

from typing import Any, NamedTuple


class Spec(NamedTuple):
    section: str
    default: Any
    min: float | None = None
    max: float | None = None
    step: float | None = None
    unit: str | None = None
    choices: tuple[str, ...] | None = None


SPECS: dict[str, Spec] = {
    # charge point
    "min_current_a": Spec("chargepoint", 6, 6, 32, 1, "A"),
    "max_current_a": Spec("chargepoint", 16, 6, 32, 1, "A"),
    "current_step_a": Spec("chargepoint", 1, 0.1, 10, 0.1, "A"),
    "voltage_v": Spec("chargepoint", 230, 200, 250, 1, "V"),
    "installed_phases": Spec("chargepoint", "3", choices=("1", "3")),
    "grid_limit_w": Spec("chargepoint", 0, 0, 50000, 100, "W"),
    "min_command_interval_s": Spec("chargepoint", 30, 5, 600, 5, "s"),
    "ack_timeout_s": Spec("chargepoint", 30, 5, 300, 5, "s"),
    "max_retries": Spec("chargepoint", 2, 0, 5, 1),
    "max_measurement_age_s": Spec("chargepoint", 90, 20, 900, 10, "s"),
    "phase_mode": Spec("chargepoint", "auto", choices=("auto", "1", "3")),
    "phase_up_delay_s": Spec("chargepoint", 600, 60, 3600, 30, "s"),
    "phase_down_delay_s": Spec("chargepoint", 300, 60, 3600, 30, "s"),
    "phase_min_interval_s": Spec("chargepoint", 900, 300, 7200, 60, "s"),
    "phase_idle_interval_s": Spec("chargepoint", 60, 30, 900, 10, "s"),
    "phase_idle_delay_s": Spec("chargepoint", 120, 30, 3600, 10, "s"),
    "phase_settle_s": Spec("chargepoint", 30, 10, 300, 5, "s"),
    "phase_timeout_s": Spec("chargepoint", 60, 10, 300, 5, "s"),
    # smart
    "pv_share_pct": Spec("smart", 100, 0, 100, 5, "%"),
    "auto_pv_share": Spec("smart", False),
    "grid_reserve_w": Spec("smart", 200, 0, 5000, 50, "W"),
    "start_delay_s": Spec("smart", 120, 0, 1800, 10, "s"),
    "stop_delay_s": Spec("smart", 180, 0, 1800, 10, "s"),
    "smoothing_s": Spec("smart", 30, 0, 300, 5, "s"),
    # planning
    "deadline_buffer_min": Spec("planning", 10, 0, 120, 5, "min"),
    "plan_current_reserve_a": Spec("planning", 1, 0, 10, 0.5, "A"),
    "endtime_band_min": Spec("planning", 5, 1, 60, 1, "min"),
    "endtime_hold_min": Spec("planning", 10, 1, 60, 1, "min"),
    "endtime_smoothing_min": Spec("planning", 5, 0, 30, 1, "min"),
    "endtime_max_changes_h": Spec("planning", 2, 1, 12, 1),
    "soc_max_age_h": Spec("planning", 24, 1, 168, 1, "h"),
    # forecast
    "base_load_w": Spec("forecast", 300, 0, 10000, 50, "W"),
    "uncertainty_pct": Spec("forecast", 20, 0, 80, 5, "%"),
    "forecast_max_age_h": Spec("forecast", 6, 1, 48, 1, "h"),
}


class SettingsError(ValueError):
    """Invalid settings; ``field`` names the offending key."""

    def __init__(self, field: str, code: str) -> None:
        super().__init__(f"{field}: {code}")
        self.field = field
        self.code = code


class Settings:
    """Validated settings with attribute access."""

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        self._data = {key: spec.default for key, spec in SPECS.items()}
        if data:
            self.update({k: v for k, v in data.items() if k in SPECS})

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        try:
            return self._data[name]
        except KeyError as err:
            raise AttributeError(name) from err

    def update(self, changes: dict[str, Any]) -> None:
        """Apply all changes or none."""
        merged = dict(self._data)
        for key, value in changes.items():
            if (spec := SPECS.get(key)) is None:
                raise SettingsError(key, "unknown_setting")
            merged[key] = _check(key, spec, value)
        if merged["max_current_a"] < merged["min_current_a"]:
            raise SettingsError("max_current_a", "max_below_min")
        self._data = merged

    def as_dict(self) -> dict[str, Any]:
        return dict(self._data)


def _check(key: str, spec: Spec, value: Any) -> Any:
    if spec.choices:
        value = str(value)
        if value not in spec.choices:
            raise SettingsError(key, "invalid_choice")
        return value
    if isinstance(spec.default, bool):
        if not isinstance(value, bool):
            raise SettingsError(key, "invalid_type")
        return value
    if isinstance(value, bool):
        raise SettingsError(key, "invalid_type")
    try:
        number = float(value)
    except (TypeError, ValueError) as err:
        raise SettingsError(key, "invalid_type") from err
    if spec.min is None or spec.max is None or not spec.min <= number <= spec.max:
        raise SettingsError(key, "out_of_range")
    return int(number) if number.is_integer() else number


def specs_as_dict() -> dict[str, dict[str, Any]]:
    return {key: spec._asdict() for key, spec in SPECS.items()}
