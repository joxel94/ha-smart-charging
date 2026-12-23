"""Sensors of the charge point."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass as Dc
from homeassistant.components.sensor import (
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.components.sensor import SensorStateClass as Sc
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SmartChargingEntry
from .core.models import PlanStatus
from .entity import SmartChargingEntity

REASONS = [
    "off", "safety_lockout", "charger_unavailable", "charger_fault", "no_vehicle",
    "current_range_invalid", "guest_target_reached", "guest_limit_reached",
    "guest_time_over", "limit_reached", "override", "fast", "plan_grid",
    "plan_grid_max", "pv_charging", "pv_bridge", "pv_hold", "pv_wait_start",
    "pv_insufficient", "grid_data_missing", "grid_limit", "phase_switching",
    "pv_short", "continuous", "min_soc", "manual",
]


def _plan(view: dict[str, Any]) -> dict[str, Any]:
    return (view.get("decision") or {}).get("plan") or {}


def _time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


@dataclass(frozen=True, kw_only=True)
class Description(SensorEntityDescription):
    value: Callable[[dict[str, Any]], Any]


SENSORS = (
    Description(key="status", device_class=Dc.ENUM, options=REASONS,
                value=lambda v: v["decision"]["reason"]),
    Description(key="target_current", device_class=Dc.CURRENT,
                native_unit_of_measurement="A",
                value=lambda v: v["decision"]["current_a"] or 0),
    Description(key="target_power", device_class=Dc.POWER, native_unit_of_measurement="W",
                value=lambda v: v["decision"]["target_power_w"]),
    Description(key="surplus", device_class=Dc.POWER, native_unit_of_measurement="W",
                state_class=Sc.MEASUREMENT, value=lambda v: v["decision"]["surplus_w"]),
    Description(key="effective_pv_share", native_unit_of_measurement="%",
                value=lambda v: v["decision"]["pv_share_pct"]),
    Description(key="active_phases", value=lambda v: v["decision"]["phases_active"]),
    Description(key="session_energy", device_class=Dc.ENERGY,
                native_unit_of_measurement="kWh", state_class=Sc.TOTAL,
                suggested_display_precision=2,
                value=lambda v: (v.get("session") or {}).get("kwh")),
    Description(key="charged_pv", device_class=Dc.ENERGY,
                native_unit_of_measurement="kWh", state_class=Sc.TOTAL_INCREASING,
                suggested_display_precision=1,
                value=lambda v: v["energy"]["total"]["pv"]),
    Description(key="charged_grid", device_class=Dc.ENERGY,
                native_unit_of_measurement="kWh", state_class=Sc.TOTAL_INCREASING,
                suggested_display_precision=1,
                value=lambda v: v["energy"]["total"]["grid"]),
    Description(key="session_duration", device_class=Dc.DURATION,
                native_unit_of_measurement="s",
                value=lambda v: (v.get("session") or {}).get("charging_s")),
    Description(key="plan_status", device_class=Dc.ENUM,
                options=[*(s.value for s in PlanStatus), "none"],
                value=lambda v: _plan(v).get("status", "none")),
    Description(key="plan_finish", device_class=Dc.TIMESTAMP,
                value=lambda v: _time(_plan(v).get("finish"))),
    Description(key="grid_start", device_class=Dc.TIMESTAMP,
                value=lambda v: _time(_plan(v).get("grid_start"))),
    Description(key="last_command", value=lambda v: v["journal"][-1]["type"]
                if v["journal"] else None),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: SmartChargingEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(SmartChargingSensor(entry.runtime_data, d) for d in SENSORS)


class SmartChargingSensor(SmartChargingEntity, SensorEntity):
    entity_description: Description

    def __init__(self, coordinator: Any, description: Description) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        return self.entity_description.value(self.view) if self.decision else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        key = self.entity_description.key
        if key == "status":
            return {k: self.decision.get(k) for k in (
                "limit", "warnings", "allowed_grid_w", "next_action")}
        if key == "last_command" and self.view["journal"]:
            last = self.view["journal"][-1]
            return {k: last[k] for k in ("ts", "value", "unit", "reason", "status",
                                         "error")}
        if key == "plan_status" and (plan := _plan(self.view)):
            return {k: plan.get(k) for k in (
                "need_kwh", "pv_kwh", "grid_kwh", "soft_end", "deadline", "target_soc",
                "target_kwh", "achievable_soc", "forecast_used")}
        return None
