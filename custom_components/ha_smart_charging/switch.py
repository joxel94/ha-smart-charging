"""Switches: automatic PV share and released control."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SmartChargingEntry
from .entity import SmartChargingEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: SmartChargingEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    c = entry.runtime_data
    async_add_entities([
        AutoShareSwitch(c, "auto_pv_share"), ControlSwitch(c, "control_active")])


class AutoShareSwitch(SmartChargingEntity, SwitchEntity):
    _attr_entity_category = EntityCategory.CONFIG

    @property
    def is_on(self) -> bool:
        return self.view["settings"]["auto_pv_share"]

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.execute("update_settings", {"settings": {"auto_pv_share": True}})

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.execute("update_settings", {"settings": {"auto_pv_share": False}})


class ControlSwitch(SmartChargingEntity, SwitchEntity):
    """Off = observation mode. Refuses to turn on without commissioning."""

    _attr_entity_category = EntityCategory.CONFIG

    @property
    def is_on(self) -> bool:
        return self.view["control_active"]

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.execute("set_control", {"active": True})

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.execute("set_control", {"active": False})
