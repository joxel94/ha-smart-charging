"""Data model of the charging control."""

from __future__ import annotations

from dataclasses import dataclass, field, fields, is_dataclass
from datetime import date, datetime
from enum import Enum, StrEnum
from typing import Any


class Mode(StrEnum):
    OFF = "off"
    SMART = "smart"
    FAST = "fast"


class ChargerState(StrEnum):
    """Normalised charger state, independent of the adapter."""

    FREE = "free"
    CONNECTED = "connected"
    CHARGING = "charging"
    PAUSED_CHARGER = "paused_charger"
    PAUSED_VEHICLE = "paused_vehicle"
    COMPLETED = "completed"
    FAULT = "fault"


class CommandType(StrEnum):
    ENABLE = "enable"
    DISABLE = "disable"
    SET_CURRENT = "set_current"
    PHASE_REQUEST = "phase_request"


class CommandStatus(StrEnum):
    CALCULATED = "calculated"
    SUPPRESSED = "suppressed"
    SENT = "sent"
    ACKNOWLEDGED = "acknowledged"
    FAILED = "failed"


class PlanStatus(StrEnum):
    ON_TRACK = "on_track"
    AT_RISK = "at_risk"
    UNREACHABLE = "unreachable"
    REACHED = "reached"
    NO_SOC = "no_soc"
    NO_ENERGY_METER = "no_energy_meter"


@dataclass(slots=True)
class Reading:
    """One external value with its quality. ``error`` is set when unusable."""

    value: Any = None
    updated: datetime | None = None
    error: str | None = "not_configured"

    @property
    def configured(self) -> bool:
        return self.error != "not_configured"

    @classmethod
    def ok(cls, value: Any, updated: datetime) -> Reading:
        return cls(value, updated, None)


@dataclass(slots=True)
class Snapshot:
    """All external inputs of one control cycle, already unit-normalised.

    Grid power is signed: import positive, export negative.
    """

    grid_w: Reading = field(default_factory=Reading)
    pv_w: Reading = field(default_factory=Reading)
    house_w: Reading = field(default_factory=Reading)
    charger_state: Reading = field(default_factory=Reading)
    vehicle_connected: Reading = field(default_factory=Reading)
    enabled: Reading = field(default_factory=Reading)
    set_current_a: Reading = field(default_factory=Reading)
    power_w: Reading = field(default_factory=Reading)
    session_kwh: Reading = field(default_factory=Reading)
    voltage_l1: Reading = field(default_factory=Reading)
    voltage_l2: Reading = field(default_factory=Reading)
    voltage_l3: Reading = field(default_factory=Reading)
    current_l1: Reading = field(default_factory=Reading)
    current_l2: Reading = field(default_factory=Reading)
    current_l3: Reading = field(default_factory=Reading)
    contactor_feedback: Reading = field(default_factory=Reading)
    interlock_ok: Reading = field(default_factory=Reading)
    feedback_from_voltage: bool = False
    soc: Reading = field(default_factory=Reading)
    vehicle_limit_soc: Reading = field(default_factory=Reading)
    range_km: Reading = field(default_factory=Reading)
    # limits reported by the hardware itself; they always win over the settings
    hw_min_current_a: float | None = None
    hw_max_current_a: float | None = None
    hw_current_step_a: float | None = None


@dataclass(slots=True)
class Release:
    """Whether commands may leave the engine. Decided outside of the UI."""

    control: bool = False
    control_reason: str = "observation_mode"
    phase: bool = False
    phase_reason: str = "phase_evidence_missing"


@dataclass(slots=True)
class VehicleProfile:
    id: str
    name: str
    icon: str = "mdi:car-electric"
    capacity_kwh: float = 60.0
    soc_entity: str | None = None
    limit_entity: str | None = None
    range_entity: str | None = None
    limit_soc: float = 100.0
    min_soc: float = 0.0  # below this Smart charges at once with full power
    max_current_a: float = 16.0
    max_power_w: float = 11000.0
    phases: int = 3
    efficiency: float = 0.9
    default_target_soc: float = 80.0
    continuous: bool = False  # Smart never pauses, at least minimum current


@dataclass(slots=True)
class ChargePlan:
    """One-off (``date``) or recurring (``weekdays``, 0 = Monday) SOC plan."""

    id: str
    vehicle_id: str
    time: str
    target_soc: float
    weekdays: list[int] = field(default_factory=list)
    date: str | None = None
    enabled: bool = True


@dataclass(slots=True)
class GuestSession:
    """Guest without SOC. Energy values count from ``start_kwh`` of the meter."""

    name: str
    started: datetime
    start_kwh: float
    phases: int = 3
    max_current_a: float = 16.0
    target_kwh: float | None = None
    end_time: datetime | None = None
    limit_kwh: float | None = None
    limit_minutes: float | None = None
    profile_id: str | None = None


@dataclass(slots=True)
class Override:
    """Fast charging until a time and/or energy limit, then Smart again."""

    started: datetime
    start_kwh: float
    until: datetime | None = None
    limit_kwh: float | None = None


@dataclass(slots=True)
class Manual:
    """Manual operation for the setup: targets of the user instead of the control."""

    until: datetime
    current_a: float
    enable: bool = False
    phases: int | None = None  # None keeps the present position
    running: bool = False  # the charger confirmed the enable
    ending: bool = False  # stops charging first, then it is over


@dataclass(slots=True)
class ChargeSession:
    started: datetime
    start_kwh: float
    charging_s: float = 0.0
    pv_kwh: float = 0.0


@dataclass(slots=True)
class PlanSlot:
    start: datetime
    pv_w: float | None
    load_w: float
    surplus_w: float
    planned_w: float
    kind: str  # idle | pv | grid


@dataclass(slots=True)
class PlanResult:
    plan_id: str
    status: PlanStatus
    deadline: datetime
    soft_end: datetime
    target_soc: float | None = None
    target_kwh: float | None = None
    need_kwh: float = 0.0
    pv_kwh: float = 0.0
    grid_kwh: float = 0.0
    grid_start: datetime | None = None
    boost_kwh: float = 0.0  # charged at once up to the minimum charge
    boost_end: datetime | None = None
    window_kwh: float = 0.0  # energy of the grid window before the departure
    pv_share_pct: float = 100.0
    finish: datetime | None = None
    achievable_soc: float | None = None
    achievable_kwh: float | None = None
    plan_current_a: float | None = None
    max_current_a: float | None = None
    phases: int = 1
    forecast_used: bool = False
    uncertainty_pct: float = 0.0
    slots: list[PlanSlot] = field(default_factory=list)


@dataclass(slots=True)
class NextAction:
    code: str
    at: datetime | None = None


@dataclass(slots=True)
class ControlDecision:
    """Result of one evaluation. ``enable`` None = charger not controllable."""

    ts: datetime
    mode: Mode
    vehicle_id: str | None
    reason: str
    limit: str
    enable: bool | None = False
    current_a: float | None = None
    phases_active: int = 1
    charge_phases: int = 1
    phases_target: int = 1
    target_power_w: float = 0.0
    surplus_w: float | None = None
    allowed_grid_w: float = 0.0
    pv_share_pct: float = 100.0
    pv_share_source: str = "manual"
    params: dict[str, Any] = field(default_factory=dict)
    next_action: NextAction = field(default_factory=lambda: NextAction("none"))
    plan: PlanResult | None = None
    endtime: dict[str, Any] | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class CommandIntent:
    type: CommandType
    value: float | int | None
    unit: str | None
    reason: str


@dataclass(slots=True)
class CommandResult:
    """Answer of a sink."""

    ok: bool
    error: str | None = None


@dataclass(slots=True)
class CommandRecord:
    id: int
    ts: datetime
    charge_point: str
    vehicle_id: str | None
    source: str
    mode: str
    type: CommandType
    value: float | int | None
    unit: str | None
    phases: int
    reason: str
    status: CommandStatus = CommandStatus.CALCULATED
    error: str | None = None
    attempt: int = 1
    updated: datetime | None = None
    measured: dict[str, Any] | None = None


def jsonable(obj: Any) -> Any:
    """Convert model objects into plain JSON types."""
    if is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: jsonable(getattr(obj, f.name)) for f in fields(obj)}
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [jsonable(v) for v in obj]
    return obj


def from_dict[T](cls: type[T], data: dict[str, Any]) -> T:
    """Build a flat dataclass, ignoring unknown keys and parsing datetimes."""
    kwargs: dict[str, Any] = {}
    for f in fields(cls):  # type: ignore[arg-type]
        if f.name not in data:
            continue
        value = data[f.name]
        if isinstance(value, str) and "datetime" in str(f.type):
            value = datetime.fromisoformat(value)
        kwargs[f.name] = value
    return cls(**kwargs)
