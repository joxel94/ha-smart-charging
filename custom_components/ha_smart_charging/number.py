"""Frequently used settings as numbers."""

from __future__ import annotations

from typing import Any

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SmartChargingEntry
from .core.settings import SPECS
from .entity import SmartChargingEntity

KEYS = ("pv_share_pct", "grid_reserve_w", "min_current_a", "max_current_a")


async def async_setup_entry(
    hass: HomeAssistant, entry: SmartChargingEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(SmartChargingNumber(entry.runtime_data, key) for key in KEYS)


class SmartChargingNumber(SmartChargingEntity, NumberEntity):
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: Any, key: str) -> None:
        super().__init__(coordinator, key)
        spec = SPECS[key]
        self._key = key
        self._attr_native_min_value = spec.min or 0
        self._attr_native_max_value = spec.max or 100
        self._attr_native_step = spec.step
        self._attr_native_unit_of_measurement = spec.unit
        self._attr_mode = NumberMode.SLIDER if spec.unit == "%" else NumberMode.BOX

    @property
    def native_value(self) -> float:
        return self.view["settings"][self._key]

    async def async_set_native_value(self, value: float) -> None:
        await self.execute("update_settings", {"settings": {self._key: value}})
