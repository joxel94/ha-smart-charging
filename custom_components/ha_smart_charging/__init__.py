"""HA Smart Charging: PV surplus charging with plans for one wallbox."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.typing import ConfigType

from .actions import async_register_services
from .card import async_add_resource, async_remove_resource, async_serve_card
from .const import DOMAIN, PLATFORMS, SIGNAL_LOADED
from .coordinator import SmartChargingCoordinator
from .storage import async_remove_store
from .websocket import async_register_websocket

type SmartChargingEntry = ConfigEntry[SmartChargingCoordinator]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register card, services and websocket API once."""
    await async_serve_card(hass)
    async_register_services(hass)
    async_register_websocket(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SmartChargingEntry) -> bool:
    coordinator = SmartChargingCoordinator(hass, entry)
    await coordinator.async_load()
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    _remove_old_entities(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await async_add_resource(hass)
    entry.async_on_unload(entry.add_update_listener(_async_reload))

    async def stop(_event: Event) -> None:
        # the charger's integration ends at the same time, so do not wait for it
        await coordinator.async_close(finish=False)
        await coordinator.async_save_now()

    entry.async_on_unload(hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, stop))
    async_dispatcher_send(hass, SIGNAL_LOADED.format(entry.entry_id), coordinator)
    return True


def _remove_old_entities(hass: HomeAssistant, entry: SmartChargingEntry) -> None:
    """Up to 2.6 there was a button to end fast charging with a limit."""
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.domain == "button":
            registry.async_remove(entity.entity_id)


async def _async_reload(hass: HomeAssistant, entry: SmartChargingEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: SmartChargingEntry) -> bool:
    coordinator = entry.runtime_data
    await coordinator.async_close()
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        if entry.disabled_by:
            await coordinator.async_stop_charging()
        await coordinator.async_save_now()
        async_dispatcher_send(hass, SIGNAL_LOADED.format(entry.entry_id), None)
    else:
        coordinator.closing = False
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: SmartChargingEntry) -> None:
    coordinator = SmartChargingCoordinator(hass, entry)
    await coordinator.async_load()
    await coordinator.async_stop_charging()
    await coordinator.async_shutdown()
    await async_remove_store(hass, entry.entry_id)
    others = hass.config_entries.async_entries(DOMAIN)
    if all(other.entry_id == entry.entry_id for other in others):
        await async_remove_resource(hass)
