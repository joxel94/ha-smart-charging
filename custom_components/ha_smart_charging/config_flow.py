"""Graphical setup: adapter, entity mapping, forecasts."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers import selector as sel

from .adapters import shelly_topac
from .const import (
    ADAPTER_GENERIC,
    ADAPTER_TOPAC,
    CONF_ADAPTER,
    CONF_DEVICE,
    CONF_ENTITIES,
    CONF_FORECAST,
    DOMAIN,
)
from .mapping import own_entities, without_own


def _entity(*domains: str, multiple: bool = False) -> sel.EntitySelector:
    return sel.EntitySelector(
        sel.EntitySelectorConfig(domain=list(domains), multiple=multiple))


SWITCH = ("switch", "input_boolean")
BINARY = ("binary_sensor", "input_boolean")
SENSOR = ("sensor", "input_number")
STATE = ("sensor", "input_select", "select")

GRID_FIELDS = {
    "grid_power": _entity(*SENSOR), "grid_invert": sel.BooleanSelector(),
    "grid_import": _entity(*SENSOR), "grid_export": _entity(*SENSOR),
    "pv_power": _entity(*SENSOR, multiple=True), "house_power": _entity(*SENSOR),
}
CHARGER_FIELDS = {
    "charger_enable": _entity(*SWITCH),
    "charger_current": _entity("number", "input_number"),
    "charger_state": _entity(*STATE), "charger_power": _entity(*SENSOR),
    "vehicle_connected": _entity(*BINARY), "session_energy": _entity(*SENSOR),
    "voltage_l1": _entity(*SENSOR), "voltage_l2": _entity(*SENSOR),
    "voltage_l3": _entity(*SENSOR), "current_l1": _entity(*SENSOR),
    "current_l2": _entity(*SENSOR), "current_l3": _entity(*SENSOR),
}
CONTACTOR_FIELDS = {
    "contactor_switch": _entity(*SWITCH), "contactor_feedback": _entity(*BINARY),
    "contactor_interlock": _entity(*BINARY),
}
UNIT = sel.SelectSelector(sel.SelectSelectorConfig(options=["W", "kW", "Wh", "kWh"]))
FORECAST_FIELDS = {
    "forecast_solar": sel.SelectSelector(
        sel.SelectSelectorConfig(options=[], multiple=True)),
    "pv_entity": _entity("sensor"), "pv_unit": UNIT,
    "load_entity": _entity("sensor"), "load_unit": UNIT,
    "load_includes_ev": sel.BooleanSelector(),
}
REQUIRED = ("charger_enable", "charger_current", "charger_state", "charger_power")


def _schema(fields: dict[str, Any], values: dict[str, Any]) -> vol.Schema:
    """Suggested values instead of defaults, so fields can be cleared."""
    return vol.Schema({
        (vol.Required if key in REQUIRED else vol.Optional)(
            key, description={"suggested_value": values.get(key)}): field
        for key, field in fields.items()
    })


def _grid_errors(data: dict[str, Any]) -> dict[str, str]:
    if data.get("grid_power") or (data.get("grid_import") and data.get("grid_export")):
        return {}
    return {"grid_power": "grid_required"}


class _MappingSteps:
    """Steps used by both the initial setup and the options dialog."""

    hass: Any

    def _mapping_schema(
        self, fields: dict[str, Any], values: dict[str, Any]
    ) -> vol.Schema:
        """Entities of this integration can neither be chosen nor be suggested."""
        own = sorted(own_entities(self.hass))
        return _schema({
            key: sel.EntitySelector(sel.EntitySelectorConfig(
                **{**field.config, "exclude_entities": own}))
            if own and isinstance(field, sel.EntitySelector) else field
            for key, field in fields.items()
        }, without_own(self.hass, values))

    def _forecast_schema(self, values: dict[str, Any]) -> vol.Schema:
        entries = self.hass.config_entries.async_entries("forecast_solar")
        fields = dict(FORECAST_FIELDS)
        fields["forecast_solar"] = sel.SelectSelector(sel.SelectSelectorConfig(
            options=[sel.SelectOptionDict(value=e.entry_id, label=e.title)
                     for e in entries], multiple=True))
        if not entries:
            del fields["forecast_solar"]
        return self._mapping_schema(
            fields, {"pv_unit": "W", "load_unit": "W", **values})


class SmartChargingConfigFlow(_MappingSteps, ConfigFlow, domain=DOMAIN):  # type: ignore[call-arg]
    VERSION = 2

    def __init__(self) -> None:
        self._data: dict[str, Any] = {CONF_ENTITIES: {}, CONF_FORECAST: {}}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> SmartChargingOptionsFlow:
        return SmartChargingOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._data[CONF_NAME] = user_input[CONF_NAME]
            self._data[CONF_ADAPTER] = user_input[CONF_ADAPTER]
            if user_input[CONF_ADAPTER] == ADAPTER_GENERIC:
                return await self.async_step_charger()
            if not (device := user_input.get(CONF_DEVICE)):
                errors[CONF_DEVICE] = "device_required"
            else:
                found = shelly_topac.detect(self.hass, device)
                if missing := [k for k in shelly_topac.REQUIRED if k not in found]:
                    errors[CONF_DEVICE] = "not_topac"
                    self.context["title_placeholders"] = {"name": ", ".join(missing)}
                else:
                    self._data[CONF_DEVICE] = device
                    self._data[CONF_ENTITIES] = dict(found)
                    return await self.async_step_charger()
        schema = vol.Schema({
            vol.Required(CONF_NAME, default="Wallbox"): str,
            vol.Required(CONF_ADAPTER, default=ADAPTER_TOPAC): sel.SelectSelector(
                sel.SelectSelectorConfig(options=[ADAPTER_TOPAC, ADAPTER_GENERIC],
                                         translation_key="adapter")),
            vol.Optional(CONF_DEVICE): sel.DeviceSelector(
                sel.DeviceSelectorConfig(integration="shelly")),
        })
        return self.async_show_form(
            step_id="user", errors=errors,
            data_schema=self.add_suggested_values_to_schema(schema, user_input))

    async def async_step_charger(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            # an abandoned dialog must not block a new one; finishing one ends the others
            await self.async_set_unique_id(
                user_input["charger_enable"], raise_on_progress=False)
            self._abort_if_unique_id_configured()
            self._data[CONF_ENTITIES] = user_input
            return await self.async_step_grid()
        return self.async_show_form(
            step_id="charger",
            data_schema=self._mapping_schema(
                CHARGER_FIELDS, self._data[CONF_ENTITIES]))

    async def async_step_grid(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors = {} if user_input is None else _grid_errors(user_input)
        if user_input is not None and not errors:
            self._data[CONF_ENTITIES] = {**self._data[CONF_ENTITIES], **user_input}
            return await self.async_step_forecast()
        return self.async_show_form(
            step_id="grid", errors=errors,
            data_schema=self._mapping_schema(GRID_FIELDS, user_input or {}))

    async def async_step_forecast(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            self._data[CONF_FORECAST] = user_input
            return self.async_create_entry(
                title=self._data.pop(CONF_NAME), data=self._data)
        return self.async_show_form(
            step_id="forecast", data_schema=self._forecast_schema({}))


class SmartChargingOptionsFlow(_MappingSteps, OptionsFlow):
    """Changes the mapping. A changed charger mapping voids the commissioning."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id="init", menu_options=["charger", "grid", "contactor", "forecast"])

    def _save(self, key: str, fields: dict[str, Any], data: dict[str, Any]
              ) -> ConfigFlowResult:
        old = self.config_entry.data.get(key, {})
        kept = {k: v for k, v in old.items() if k not in fields}
        self.hass.config_entries.async_update_entry(
            self.config_entry, data={**self.config_entry.data, key: {**kept, **data}})
        return self.async_create_entry(data={})

    async def _entity_step(
        self, step: str, fields: dict[str, Any], data: dict[str, Any] | None,
        errors: dict[str, str] | None = None,
    ) -> ConfigFlowResult:
        if data is not None and not errors:
            return self._save(CONF_ENTITIES, fields, data)
        return self.async_show_form(
            step_id=step, errors=errors,
            data_schema=self._mapping_schema(
                fields, data or self.config_entry.data[CONF_ENTITIES]))

    async def async_step_charger(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._entity_step("charger", CHARGER_FIELDS, user_input)

    async def async_step_grid(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors = _grid_errors(user_input) if user_input is not None else None
        return await self._entity_step("grid", GRID_FIELDS, user_input, errors)

    async def async_step_contactor(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._entity_step("contactor", CONTACTOR_FIELDS, user_input)

    async def async_step_forecast(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self._save(CONF_FORECAST, FORECAST_FIELDS, user_input)
        return self.async_show_form(
            step_id="forecast", data_schema=self._forecast_schema(
                self.config_entry.data.get(CONF_FORECAST, {})))
