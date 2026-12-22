"""Diagnostics download without personal data."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import SmartChargingEntry

REDACT = {"name", "person", "reference", "manufacturer_approval", "legacy_v1", "title"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SmartChargingEntry
) -> dict[str, Any]:
    return async_redact_data(
        {"entry": dict(entry.data), "state": entry.runtime_data.data}, REDACT)
