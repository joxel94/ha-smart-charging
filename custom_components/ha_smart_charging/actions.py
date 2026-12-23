"""User actions, shared by Home Assistant services and the card."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any, NamedTuple
from uuid import uuid4

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .core.engine import EngineError
from .core.models import ChargePlan, Mode, VehicleProfile
from .core.settings import SettingsError

if TYPE_CHECKING:
    from .coordinator import SmartChargingCoordinator

ATTR_ENTRY = "config_entry_id"
TRUE = vol.All(cv.boolean, vol.IsTrue())
TEXT = vol.All(cv.string, vol.Strip, vol.Length(min=2, max=200))


def _num(low: float, high: float) -> Any:
    return vol.All(vol.Coerce(float), vol.Range(min=low, max=high))


def _clock(value: Any) -> str:
    return cv.time(value).strftime("%H:%M")


def _day(value: Any) -> str:
    return cv.date(value).isoformat()


def _when(value: Any) -> Any:
    """Datetime in UTC; values without zone are local time."""
    parsed = cv.datetime(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt_util.get_default_time_zone())
    return dt_util.as_utc(parsed)


def _set_mode(c: SmartChargingCoordinator, d: dict[str, Any]) -> None:
    c.engine.set_mode(Mode(d["mode"]))


def _select_vehicle(c: SmartChargingCoordinator, d: dict[str, Any]) -> None:
    c.engine.select_vehicle(d["vehicle_id"])


def _start_guest(c: SmartChargingCoordinator, d: dict[str, Any]) -> None:
    data = dict(d)
    if data.pop("save_profile", False):
        profile_id = uuid4().hex
        c.engine.guest_profiles[profile_id] = {
            "id": profile_id, "name": data.get("name") or "Gast",
            "phases": data.get("phases", 3),
            "max_current_a": data.get("max_current_a", 16.0),
        }
        data["profile_id"] = profile_id
    c.engine.start_guest(dt_util.utcnow(), **data)


def _delete_guest(c: SmartChargingCoordinator, d: dict[str, Any]) -> None:
    if c.engine.guest_profiles.pop(d["profile_id"], None) is None:
        raise EngineError("unknown_guest")


def _start_override(c: SmartChargingCoordinator, d: dict[str, Any]) -> None:
    c.engine.start_override(dt_util.utcnow(), d.get("until"), d.get("limit_kwh"))


def _save_vehicle(c: SmartChargingCoordinator, d: dict[str, Any]) -> None:
    c.engine.save_vehicle(VehicleProfile(**{"id": uuid4().hex, **d}))


def _save_plan(c: SmartChargingCoordinator, d: dict[str, Any]) -> None:
    c.engine.save_plan(ChargePlan(**{"id": uuid4().hex, **d}), dt_util.utcnow())


def _set_control(c: SmartChargingCoordinator, d: dict[str, Any]) -> None:
    if d["active"] and "control" not in c.commissioning:
        raise EngineError("commissioning_missing")
    c.control_active = d["active"]


def _activate_control(c: SmartChargingCoordinator, d: dict[str, Any]) -> None:
    """Commissioning: the checks are confirmed once, from then on it regulates."""
    if c.adapter_problems():
        raise EngineError("adapter_not_verified")
    c.control_active = True
    c.commissioning["control"] = {
        **d, "recorded": dt_util.utcnow().isoformat(),
        "fingerprint": c.fingerprint(),
    }


def _start_manual(c: SmartChargingCoordinator, d: dict[str, Any]) -> None:
    if c.adapter_problems():
        raise EngineError("adapter_not_verified")
    c.engine.snapshot = c.adapter.snapshot(c.engine.vehicle)
    c.engine.start_manual(dt_util.utcnow())


def _confirm_phase(c: SmartChargingCoordinator, d: dict[str, Any]) -> None:
    if c.phase_problems():
        raise EngineError("phase_hardware_missing")
    if c.entities.get("contactor_interlock") and not (
        d.get("interlock_checked") and d.get("interlock_description")
    ):
        raise EngineError("interlock_not_checked")
    c.commissioning["phase"] = {
        **d, "recorded": dt_util.utcnow().isoformat(),
        "fingerprint": c.phase_fingerprint(),
    }


def _revoke(c: SmartChargingCoordinator, d: dict[str, Any]) -> None:
    c.commissioning.pop(d["scope"], None)
    if d["scope"] == "control":
        c.control_active = False


class Action(NamedTuple):
    schema: dict[Any, Any]
    run: Callable[[SmartChargingCoordinator, dict[str, Any]], None]
    admin: bool = False


ACTIONS: dict[str, Action] = {
    "set_mode": Action(
        {vol.Required("mode"): vol.In([m.value for m in Mode])}, _set_mode),
    "select_vehicle": Action({vol.Required("vehicle_id"): cv.string}, _select_vehicle),
    "start_guest": Action({
        vol.Optional("name"): TEXT,
        vol.Optional("profile_id"): cv.string,
        vol.Optional("phases"): vol.All(vol.Coerce(int), vol.In([1, 2, 3])),
        vol.Optional("max_current_a"): _num(6, 32),
        vol.Optional("target_kwh"): _num(0.1, 200),
        vol.Optional("end_time"): _when,
        vol.Optional("limit_kwh"): _num(0.1, 200),
        vol.Optional("limit_minutes"): _num(1, 10080),
        vol.Optional("save_profile"): cv.boolean,
    }, _start_guest),
    "end_guest": Action({}, lambda c, d: c.engine.end_guest()),
    "delete_guest_profile": Action(
        {vol.Required("profile_id"): cv.string}, _delete_guest),
    "start_override": Action({
        vol.Optional("until"): _when, vol.Optional("limit_kwh"): _num(0.1, 200),
    }, _start_override),
    "cancel_override": Action({}, lambda c, d: c.engine.cancel_override()),
    "set_continuous": Action(
        {vol.Required("value"): vol.In(["off", "once", "always"])},
        lambda c, d: c.engine.set_continuous(d["value"])),
    "set_limit": Action({vol.Required("limit_soc"): _num(10, 100)},
                        lambda c, d: c.engine.set_limit(d["limit_soc"])),
    "save_plan": Action({
        vol.Optional("id"): cv.string,
        vol.Required("vehicle_id"): cv.string,
        vol.Required("time"): _clock,
        vol.Required("target_soc"): _num(1, 100),
        vol.Optional("weekdays"): vol.All(
            cv.ensure_list, [vol.All(vol.Coerce(int), vol.Range(min=0, max=6))]),
        vol.Optional("date"): vol.Any(None, _day),
        vol.Optional("enabled"): cv.boolean,
    }, _save_plan),
    "delete_plan": Action({vol.Required("id"): cv.string},
                          lambda c, d: c.engine.delete_plan(d["id"])),
    "save_vehicle": Action({
        vol.Optional("id"): cv.string,
        vol.Required("name"): TEXT,
        vol.Optional("icon"): cv.icon,
        vol.Optional("capacity_kwh"): _num(1, 300),
        vol.Optional("soc_entity"): vol.Any(None, cv.entity_id),
        vol.Optional("limit_entity"): vol.Any(None, cv.entity_id),
        vol.Optional("range_entity"): vol.Any(None, cv.entity_id),
        vol.Optional("limit_soc"): _num(10, 100),
        vol.Optional("min_soc"): _num(0, 100),
        vol.Optional("max_current_a"): _num(6, 32),
        vol.Optional("max_power_w"): _num(1380, 22000),
        vol.Optional("phases"): vol.All(vol.Coerce(int), vol.In([1, 2, 3])),
        vol.Optional("efficiency"): _num(0.5, 1),
        vol.Optional("default_target_soc"): _num(10, 100),
        vol.Optional("continuous"): cv.boolean,
    }, _save_vehicle, True),
    "delete_vehicle": Action({vol.Required("vehicle_id"): cv.string},
                             lambda c, d: c.engine.delete_vehicle(d["vehicle_id"]), True),
    "update_settings": Action({vol.Required("settings"): dict},
                              lambda c, d: c.engine.settings.update(d["settings"]), True),
    "acknowledge_fault": Action(
        {vol.Required("inspected"): TRUE},
        lambda c, d: c.engine.acknowledge_fault(dt_util.utcnow()), True),
    "set_control": Action({vol.Required("active"): cv.boolean}, _set_control, True),
    "activate_control": Action({
        vol.Required("limits_checked"): TRUE,
        vol.Required("stop_checked"): TRUE,
        vol.Required("readback_checked"): TRUE,
    }, _activate_control, True),
    "start_manual": Action({}, _start_manual, True),
    "set_manual": Action({
        vol.Optional("enable"): cv.boolean, vol.Optional("current_a"): _num(6, 32),
        vol.Optional("phases"): vol.All(vol.Coerce(int), vol.In([1, 3])),
    }, lambda c, d: c.engine.set_manual(dt_util.utcnow(), **d), True),
    "end_manual": Action({}, lambda c, d: c.engine.end_manual()),
    "confirm_phase_commissioning": Action({
        vol.Required("person"): TEXT, vol.Required("reference"): TEXT,
        vol.Required("date"): _day,
        vol.Optional("interlock_description"): TEXT,
        vol.Required("contactor_type"): TEXT,
        vol.Optional("interlock_checked"): TRUE,
        vol.Required("feedback_checked"): TRUE,
        vol.Required("neutral_not_switched"): TRUE,
    }, _confirm_phase, True),
    "revoke_commissioning": Action(
        {vol.Required("scope"): vol.In(["control", "phase"])}, _revoke, True),
}


def preview_plan(
    coordinator: SmartChargingCoordinator, data: dict[str, Any]
) -> dict[str, Any]:
    """Calculate a plan without storing it. Only for the card."""
    plan = vol.Schema(ACTIONS["save_plan"].schema)(data)
    return coordinator.engine.preview_plan(
        ChargePlan(**{"id": "", **plan}), dt_util.utcnow())


async def async_execute(
    coordinator: SmartChargingCoordinator, name: str, data: dict[str, Any]
) -> None:
    """Validate, apply, persist and evaluate immediately."""
    action = ACTIONS[name]
    action.run(coordinator, vol.Schema(action.schema)(data))
    await coordinator.async_save_now()
    await coordinator.async_refresh()


@callback
def get_coordinator(
    hass: HomeAssistant, entry_id: str | None
) -> SmartChargingCoordinator:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if entry_id is None and len(entries) == 1:
        return entries[0].runtime_data
    for entry in entries:
        if entry.entry_id == entry_id:
            return entry.runtime_data
    raise ServiceValidationError(
        translation_domain=DOMAIN, translation_key="unknown_charge_point")


@callback
def async_register_services(hass: HomeAssistant) -> None:
    async def handle(call: ServiceCall) -> None:
        data = dict(call.data)
        coordinator = get_coordinator(hass, data.pop(ATTR_ENTRY, None))
        try:
            await async_execute(coordinator, call.service, data)
        except EngineError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key=str(err)) from err
        except SettingsError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="invalid_setting",
                translation_placeholders={"field": err.field, "code": err.code},
            ) from err

    for name, action in ACTIONS.items():
        schema = vol.Schema({vol.Optional(ATTR_ENTRY): cv.string, **action.schema})
        if action.admin:
            async_register_admin_service(hass, DOMAIN, name, handle, schema)
        else:
            hass.services.async_register(DOMAIN, name, handle, schema)
