"""Own entities must never be used as inputs: they only repeat the last result."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN


def own_entities(hass: HomeAssistant) -> set[str]:
    return {
        e.entity_id for e in er.async_get(hass).entities.values()
        if e.platform == DOMAIN}


def without_own(hass: HomeAssistant, values: dict[str, Any]) -> dict[str, Any]:
    """The same mapping without entities of this integration."""
    own, result = own_entities(hass), {}
    for key, value in values.items():
        if isinstance(value, list):
            value = [v for v in value if v not in own]
        elif isinstance(value, str) and value in own:
            continue
        result[key] = value
    return result
