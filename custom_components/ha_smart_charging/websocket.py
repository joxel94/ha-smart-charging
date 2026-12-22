"""Websocket API of the card."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .actions import ACTIONS, async_execute, get_coordinator, preview_plan
from .const import DOMAIN
from .core.engine import EngineError
from .core.settings import SettingsError

PREVIEW = "preview_plan"


@callback
def async_register_websocket(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_list)
    websocket_api.async_register_command(hass, ws_subscribe)
    websocket_api.async_register_command(hass, ws_command)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/list"})
@callback
def ws_list(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    connection.send_result(msg["id"], [
        {"entry_id": entry.entry_id, "title": entry.title}
        for entry in hass.config_entries.async_loaded_entries(DOMAIN)
    ])


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/subscribe", vol.Optional("entry_id"): str,
})
@callback
def ws_subscribe(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    try:
        coordinator = get_coordinator(hass, msg.get("entry_id"))
    except ServiceValidationError:
        connection.send_error(msg["id"], "unknown_charge_point", "Unknown charge point")
        return

    @callback
    def push() -> None:
        connection.send_message(websocket_api.event_message(msg["id"], {
            **(coordinator.data or {}), "available": coordinator.last_update_success,
            "admin": connection.user.is_admin,
        }))

    connection.subscriptions[msg["id"]] = coordinator.async_add_listener(push)
    connection.send_result(msg["id"])
    push()


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/command", vol.Optional("entry_id"): str,
    vol.Required("action"): vol.In([*ACTIONS, PREVIEW]),
    vol.Optional("data", default=dict): dict,
})
@websocket_api.async_response
async def ws_command(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Execute an action. Errors carry a code and the affected field."""
    action, result = msg["action"], None
    if action != PREVIEW and ACTIONS[action].admin and not connection.user.is_admin:
        connection.send_error(msg["id"], "unauthorized", "Admin required")
        return
    try:
        coordinator = get_coordinator(hass, msg.get("entry_id"))
        if action == PREVIEW:
            result = preview_plan(coordinator, msg["data"])
        else:
            await async_execute(coordinator, action, msg["data"])
    except vol.Invalid as err:
        path = ".".join(str(part) for part in err.path)
        connection.send_error(msg["id"], "invalid", f"{path}|{err.error_message}"
                              if hasattr(err, "error_message") else f"{path}|{err}")
    except SettingsError as err:
        connection.send_error(msg["id"], err.code, f"{err.field}|{err.code}")
    except EngineError as err:
        connection.send_error(msg["id"], str(err), f"|{err}")
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "failed", f"|{err}")
    else:
        connection.send_result(msg["id"], result)
