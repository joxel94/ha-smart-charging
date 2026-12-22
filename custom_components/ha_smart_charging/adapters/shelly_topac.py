"""Shelly TopAC Portable EV Charger 11 kW via the official Shelly integration.

Entity roles were taken from the source of the Home Assistant 2026.12 Shelly
integration (``start_charging``, ``current_limit``, ``work_state``,
``energy_charge``, ``phase_info``). Behaviour of a concrete firmware still has
to be confirmed on the device, which is what the commissioning record is for.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

# mapping key -> (entity domain, suffix of the Shelly unique id)
ROLES = {
    "charger_enable": ("switch", "boolean_start_charging"),
    "charger_current": ("number", "number_current_limit"),
    "charger_state": ("sensor", "enum_work_state"),
    "session_energy": ("sensor", "number_energy_charge"),
    "charger_power": ("sensor", "object_total_power"),
    "voltage_l1": ("sensor", "object_phase_a_voltage"),
    "voltage_l2": ("sensor", "object_phase_b_voltage"),
    "voltage_l3": ("sensor", "object_phase_c_voltage"),
    "current_l1": ("sensor", "object_phase_a_current"),
    "current_l2": ("sensor", "object_phase_b_current"),
    "current_l3": ("sensor", "object_phase_c_current"),
}
REQUIRED = ("charger_enable", "charger_current", "charger_state", "charger_power")


def detect(hass: HomeAssistant, device_id: str) -> dict[str, str]:
    """Map the entities of a Shelly device by role instead of by name."""
    found: dict[str, str] = {}
    registry = er.async_get(hass)
    for entry in er.async_entries_for_device(registry, device_id):
        if entry.platform != "shelly":
            continue
        for key, (domain, suffix) in ROLES.items():
            if entry.domain == domain and entry.unique_id.endswith(f"-{suffix}"):
                found[key] = entry.entity_id
    return found


def verify(hass: HomeAssistant, entities: dict[str, Any]) -> list[str]:
    """Problems that make writing to this mapping unsafe."""
    problems = []
    registry = er.async_get(hass)
    devices = set()
    for key in REQUIRED:
        entry = registry.async_get(entities.get(key) or "")
        domain, suffix = ROLES[key]
        if (
            entry is None
            or entry.platform != "shelly"
            or entry.domain != domain
            or not entry.unique_id.endswith(f"-{suffix}")
        ):
            problems.append(f"not_topac:{key}")
        else:
            devices.add(entry.device_id)
    if len(devices) > 1:
        problems.append("different_devices")
    return problems


def firmware(hass: HomeAssistant, entities: dict[str, Any]) -> str:
    entry = er.async_get(hass).async_get(entities.get("charger_enable") or "")
    device = (
        dr.async_get(hass).async_get(entry.device_id)
        if entry and entry.device_id else None
    )
    if device is None:
        return "unknown"
    return f"{device.model_id or device.model} {device.sw_version}"
