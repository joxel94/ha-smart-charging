"""Single status sensor, clearly marked as simulation."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import TestLabEntry
from .coordinator import TestLabCoordinator


async def async_setup_entry(
    hass: HomeAssistant, entry: TestLabEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([TestLabStatus(entry.runtime_data)])


class TestLabStatus(CoordinatorEntity[TestLabCoordinator], SensorEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "simulation"

    def __init__(self, coordinator: TestLabCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_simulation"

    @property
    def native_value(self) -> str:
        return "running" if self.coordinator.data["running"] else "paused"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data
        return {"simulated_time": data["now"], "scenario": data["scenario"],
                "decision": data["decision"]["reason"], "hardware_control": False}
