"""Common entity base."""

from __future__ import annotations

from typing import Any

from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .actions import async_execute
from .const import DOMAIN, VERSION
from .coordinator import SmartChargingCoordinator
from .core.engine import EngineError


class SmartChargingEntity(CoordinatorEntity[SmartChargingCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: SmartChargingCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)}, name=entry.title,
            manufacturer="HA Smart Charging", sw_version=VERSION,
            entry_type=DeviceEntryType.SERVICE)

    @property
    def view(self) -> dict[str, Any]:
        return self.coordinator.data

    @property
    def decision(self) -> dict[str, Any]:
        return self.view.get("decision") or {}

    async def execute(self, action: str, data: dict[str, Any] | None = None) -> None:
        try:
            await async_execute(self.coordinator, action, data or {})
        except EngineError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key=str(err)) from err
