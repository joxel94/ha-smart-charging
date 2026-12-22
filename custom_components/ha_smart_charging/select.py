"""Mode, vehicle and phase selection."""

from __future__ import annotations

from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SmartChargingEntry
from .entity import SmartChargingEntity

GUEST = "guest"


async def async_setup_entry(
    hass: HomeAssistant, entry: SmartChargingEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    c = entry.runtime_data
    async_add_entities([
        ModeSelect(c, "mode"), ContinuousSelect(c, "continuous"),
        PhaseSelect(c, "phase_mode"), VehicleSelect(c, "vehicle")])


class ModeSelect(SmartChargingEntity, SelectEntity):
    _attr_options = ["off", "smart", "fast"]  # noqa: RUF012

    @property
    def current_option(self) -> str:
        return self.view["mode"]

    async def async_select_option(self, option: str) -> None:
        await self.execute("set_mode", {"mode": option})


class ContinuousSelect(SmartChargingEntity, SelectEntity):
    _attr_options = ["off", "once", "always"]  # noqa: RUF012

    @property
    def current_option(self) -> str:
        return self.view["continuous"]

    async def async_select_option(self, option: str) -> None:
        await self.execute("set_continuous", {"value": option})


class PhaseSelect(SmartChargingEntity, SelectEntity):
    _attr_options = ["auto", "1", "3"]  # noqa: RUF012

    @property
    def current_option(self) -> str:
        return self.view["settings"]["phase_mode"]

    async def async_select_option(self, option: str) -> None:
        await self.execute("update_settings", {"settings": {"phase_mode": option}})


class VehicleSelect(SmartChargingEntity, SelectEntity):
    """Manual selection. This is not a vehicle recognition."""

    def _names(self) -> dict[str, str]:
        """Unique label per vehicle, even with identical names."""
        names: dict[str, str] = {}
        for vehicle in self.view["vehicles"]:
            label = vehicle["name"]
            if label in names or label == GUEST:
                label = f"{label} ({vehicle['id'][:4]})"
            names[label] = vehicle["id"]
        return names

    @property
    def options(self) -> list[str]:
        return [*self._names(), GUEST]

    @property
    def current_option(self) -> str | None:
        if self.view["guest"]:
            return GUEST
        current = self.view["vehicle_id"]
        return next((n for n, i in self._names().items() if i == current), None)

    async def async_select_option(self, option: str) -> None:
        if option == GUEST:
            await self.execute("start_guest")
        else:
            await self.execute("select_vehicle", {"vehicle_id": self._names()[option]})

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"vehicle_id": self.view["vehicle_id"]}
