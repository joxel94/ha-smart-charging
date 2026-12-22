"""Buttons of the charge point."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SmartChargingEntry
from .entity import SmartChargingEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: SmartChargingEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([CancelOverrideButton(entry.runtime_data, "cancel_override")])


class CancelOverrideButton(SmartChargingEntity, ButtonEntity):
    """The fault acknowledgement is an action only, as it needs a confirmation."""

    @property
    def available(self) -> bool:
        return super().available and self.view["override"] is not None

    async def async_press(self) -> None:
        await self.execute("cancel_override")
