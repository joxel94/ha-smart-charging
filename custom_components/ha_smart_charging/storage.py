"""Versioned persistence of one charge point."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .core.settings import SPECS, Settings, SettingsError

STORAGE_VERSION = 2


def _items(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, dict):
        return [{"id": key, **value} for key, value in raw.items()
                if isinstance(value, dict)]
    return [dict(item) for item in raw or [] if isinstance(item, dict)]


def migrate_v1(old: dict[str, Any]) -> dict[str, Any]:
    """Convert v1.x data.

    No released v1.x schema was available, so this accepts the plausible field
    names and always keeps the untouched original in ``legacy_v1``.
    """
    vehicles, plans = [], []
    for item in _items(old.get("vehicles")):
        vehicle: dict[str, Any] = {
            "id": str(item.get("id") or uuid4().hex),
            "name": item.get("name") or "Fahrzeug",
        }
        aliases = {
            "capacity_kwh": ("capacity_kwh", "battery_kwh", "capacity"),
            "soc_entity": ("soc_entity", "soc_sensor"),
            "limit_soc": ("limit_soc", "charge_limit"),
            "max_current_a": ("max_current_a", "max_current"),
            "phases": ("phases",),
            "efficiency": ("efficiency",),
            "default_target_soc": ("default_target_soc", "target_soc"),
        }
        for key, names in aliases.items():
            value = next((item[n] for n in names if item.get(n) is not None), None)
            if value is not None:
                vehicle[key] = value
        if vehicle.get("efficiency", 0) > 1:
            vehicle["efficiency"] /= 100
        vehicles.append(vehicle)
        for plan in _items(item.get("plans")):
            plans.append({**plan, "vehicle_id": vehicle["id"]})
    plans += _items(old.get("plans"))
    ids = [v["id"] for v in vehicles]
    converted = []
    for plan in plans:
        vehicle_id = str(plan.get("vehicle_id") or (ids[0] if len(ids) == 1 else ""))
        when = plan.get("time") or plan.get("departure")
        target = plan.get("target_soc", plan.get("target"))
        if vehicle_id in ids and when and target is not None:
            converted.append({
                "id": str(plan.get("id") or uuid4().hex), "vehicle_id": vehicle_id,
                "time": str(when)[:5], "target_soc": float(target),
                "weekdays": list(plan.get("weekdays") or []), "date": plan.get("date"),
                "enabled": bool(plan.get("enabled", True)),
            })
    settings = Settings()
    for key, value in (old.get("settings") or {}).items():
        if key in SPECS:
            try:
                settings.update({key: value})
            except SettingsError:
                continue
    return {
        "engine": {
            # never start charging on its own after an upgrade
            "mode": "off", "vehicles": vehicles, "plans": converted,
            "vehicle_id": old.get("vehicle_id"), "settings": settings.as_dict(),
        },
        "commissioning": {}, "control_active": False, "legacy_v1": old,
    }


class SmartChargingStore(Store[dict[str, Any]]):
    async def _async_migrate_func(
        self, old_major_version: int, old_minor_version: int, old_data: dict[str, Any]
    ) -> dict[str, Any]:
        return migrate_v1(old_data) if old_major_version < 2 else old_data


def get_store(hass: HomeAssistant, entry_id: str) -> SmartChargingStore:
    return SmartChargingStore(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}")


async def async_remove_store(hass: HomeAssistant, entry_id: str) -> None:
    await get_store(hass, entry_id).async_remove()
