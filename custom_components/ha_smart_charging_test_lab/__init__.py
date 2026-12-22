"""HA Smart Charging Test Lab - no hardware control."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.typing import ConfigType

from custom_components import ha_smart_charging as product
from custom_components.ha_smart_charging.core.settings import SettingsError

from .const import CARD_FILE, DOMAIN, FRONTEND_URL
from .coordinator import TestLabCoordinator
from .simulation import EngineError, SimulationError

type TestLabEntry = ConfigEntry[TestLabCoordinator]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.SENSOR]
ERRORS = (SimulationError, EngineError, KeyError, TypeError, ValueError)
SERVICES: dict[str, dict[Any, Any]] = {
    "step": {vol.Optional("steps"): vol.All(vol.Coerce(int), vol.Range(1, 3000)),
             vol.Optional("step_s"): vol.All(vol.Coerce(int), vol.Range(1, 900))},
    "run": {vol.Optional("speed"): vol.All(vol.Coerce(int), vol.Range(1, 3600))},
    "pause": {},
    "reset": {},
    "load_scenario": {vol.Required("key"): cv.string},
    "set_inputs": {vol.Required("inputs"): dict},
}


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    own, shared = Path(__file__).parent / "frontend", product.FRONTEND
    digest = await hass.async_add_executor_job(product.frontend_hash, own, shared)
    url = f"{FRONTEND_URL}/{digest}"
    await hass.http.async_register_static_paths([
        StaticPathConfig(f"{url}/shared", str(shared), False),
        StaticPathConfig(url, str(own), False),
    ])
    add_extra_js_url(hass, f"{url}/{CARD_FILE}")
    websocket_api.async_register_command(hass, ws_subscribe)
    websocket_api.async_register_command(hass, ws_command)

    async def handle(call: ServiceCall) -> None:
        if (coordinator := _coordinator(hass)) is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="not_loaded")
        data = call.data.get("inputs") if call.service == "set_inputs" else call.data
        try:
            await coordinator.async_perform(call.service, dict(data or {}))
        except ERRORS as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="refused",
                translation_placeholders={"error": str(err)}) from err

    for name, schema in SERVICES.items():
        async_register_admin_service(hass, DOMAIN, name, handle, vol.Schema(schema))
    return True


async def async_setup_entry(hass: HomeAssistant, entry: TestLabEntry) -> bool:
    coordinator = TestLabCoordinator(hass, entry)
    await coordinator.async_load()
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: TestLabEntry) -> bool:
    entry.runtime_data.simulation.running = False
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


@callback
def _coordinator(hass: HomeAssistant) -> TestLabCoordinator | None:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    return entries[0].runtime_data if entries else None


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/subscribe"})
@callback
def ws_subscribe(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    if (coordinator := _coordinator(hass)) is None:
        connection.send_error(msg["id"], "not_loaded", "Test Lab not loaded")
        return
    last: list[Any] = [None]

    @callback
    def push() -> None:
        if coordinator.data is last[0]:
            return  # paused: nothing new
        last[0] = coordinator.data
        connection.send_message(websocket_api.event_message(msg["id"], {
            **coordinator.data, "available": True, "admin": connection.user.is_admin}))

    connection.subscriptions[msg["id"]] = coordinator.async_add_listener(push)
    connection.send_result(msg["id"])
    push()


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/command", vol.Required("action"): str,
    vol.Optional("data", default=dict): dict,
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_command(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    if (coordinator := _coordinator(hass)) is None:
        connection.send_error(msg["id"], "not_loaded", "Test Lab not loaded")
        return
    try:
        result = await coordinator.async_perform(msg["action"], msg["data"])
    except ERRORS as err:
        text = str(err)
        if isinstance(err, SettingsError):
            text = f"{err.field}|{err.code}"
        elif isinstance(err, KeyError):
            text = f"{text.strip(chr(39))}|required"
        elif "|" not in text:
            text = f"|{text}"
        connection.send_error(msg["id"], text.split("|")[1], text)
    else:
        connection.send_result(msg["id"], result)
