"""HA Smart Charging: PV surplus charging with plans for one wallbox."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .actions import async_register_services
from .const import CARD_FILE, DOMAIN, FRONTEND_URL, PLATFORMS
from .coordinator import SmartChargingCoordinator
from .storage import async_remove_store
from .websocket import async_register_websocket

type SmartChargingEntry = ConfigEntry[SmartChargingCoordinator]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


FRONTEND = Path(__file__).parent / "frontend"


def frontend_hash(*folders: Path) -> str:
    """Changes with the content of any card file.

    It is part of the path, so relative imports of the card get it as well and no
    browser keeps an old module next to a new one.
    """
    digest = sha256()
    for file in sorted(f for folder in folders for f in folder.glob("*.js")):
        digest.update(file.read_bytes())
    return digest.hexdigest()[:12]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register card, services and websocket API once."""
    url = f"{FRONTEND_URL}/{await hass.async_add_executor_job(frontend_hash, FRONTEND)}"
    await hass.http.async_register_static_paths(
        [StaticPathConfig(url, str(FRONTEND), cache_headers=False)]
    )
    add_extra_js_url(hass, f"{url}/{CARD_FILE}")
    async_register_services(hass)
    async_register_websocket(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SmartChargingEntry) -> bool:
    coordinator = SmartChargingCoordinator(hass, entry)
    await coordinator.async_load()
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: SmartChargingEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: SmartChargingEntry) -> bool:
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.async_save_now()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: SmartChargingEntry) -> None:
    await async_remove_store(hass, entry.entry_id)
