"""Binary sensors of the charge point."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass as Dc
from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SmartChargingEntry
from .entity import SmartChargingEntity

SENSORS = {
    "charging": (Dc.BATTERY_CHARGING,
                 lambda v: v["measured"]["charger_state"]["value"] == "charging"),
    "vehicle_connected": (Dc.PLUG, lambda v: v.get("session") is not None),
    "problem": (Dc.PROBLEM, lambda v: v["phase"]["state"] == "fault_lockout"
                or "adapter_fault" in v["decision"]["warnings"]
                or v["decision"]["reason"] in ("charger_fault", "charger_unavailable")),
    "control_released": (None, lambda v: v["release"]["control"]),
}


async def async_setup_entry(
    hass: HomeAssistant, entry: SmartChargingEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(
        SmartChargingBinarySensor(entry.runtime_data, key, *spec)
        for key, spec in SENSORS.items())


class SmartChargingBinarySensor(SmartChargingEntity, BinarySensorEntity):
    def __init__(self, coordinator: Any, key: str, device_class: Any, value: Any) -> None:
        super().__init__(coordinator, key)
        self._attr_device_class = device_class
        self._value = value

    @property
    def is_on(self) -> bool | None:
        return self._value(self.view) if self.decision else None
