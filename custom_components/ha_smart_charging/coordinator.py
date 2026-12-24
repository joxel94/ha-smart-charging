"""Runs the engine periodically and owns every state change."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .adapters import shelly_topac
from .adapters.command_sink import HardwareCommandSink
from .adapters.entity_adapter import EntityAdapter
from .const import (
    ADAPTER_GENERIC,
    ADAPTER_TOPAC,
    CONF_ADAPTER,
    CONF_ENTITIES,
    CONF_FORECAST,
    DOMAIN,
    FORECAST_INTERVAL,
    FORECAST_RETRY,
    UPDATE_INTERVAL,
)
from .core.engine import Engine, run_cycle
from .core.forecast import ForecastSeries, add_series, parse_series
from .core.models import Release, jsonable
from .core.settings import specs_as_dict
from .storage import get_store

_LOGGER = logging.getLogger(__name__)
SAVE_DELAY = 30


class SmartChargingCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """One engine, one adapter and one sink per charge point."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=f"{DOMAIN} {entry.title}",
            update_interval=UPDATE_INTERVAL,
        )
        self.entities: dict[str, Any] = entry.data[CONF_ENTITIES]
        self.forecast_config: dict[str, Any] = entry.data.get(CONF_FORECAST, {})
        self.adapter_type: str = entry.data.get(CONF_ADAPTER, ADAPTER_GENERIC)
        self.engine = Engine(entry.entry_id, tz=hass.config.time_zone)
        self.adapter = EntityAdapter(
            hass, self.entities, self.adapter_type == ADAPTER_TOPAC)
        self.sink = HardwareCommandSink(hass, self.entities, self.release)
        self.commissioning: dict[str, Any] = {}
        self.control_active = False
        self.legacy: dict[str, Any] | None = None
        self._store = get_store(hass, entry.entry_id)
        self._lock = asyncio.Lock()
        self._forecast_at: datetime | None = None

    # -- persistence ------------------------------------------------------

    async def async_load(self) -> None:
        if data := await self._store.async_load():
            self.engine.load(data.get("engine", {}), dt_util.utcnow())
            self.commissioning = data.get("commissioning", {})
            self.control_active = data.get("control_active", False)
            self.legacy = data.get("legacy_v1")

    def _dump(self) -> dict[str, Any]:
        data = {
            "engine": self.engine.dump(), "commissioning": self.commissioning,
            "control_active": self.control_active,
        }
        if self.legacy is not None:
            data["legacy_v1"] = self.legacy
        return data

    async def async_save_now(self) -> None:
        await self._store.async_save(self._dump())

    # -- release ----------------------------------------------------------

    def fingerprint(self) -> str:
        """Changes with firmware, adapter or mapping and voids the release."""
        keys = ("charger_enable", "charger_current", "charger_state", "charger_power")
        parts = [self.adapter_type, *(str(self.entities.get(k)) for k in keys)]
        if self.adapter_type == ADAPTER_TOPAC:
            parts.append(shelly_topac.firmware(self.hass, self.entities))
        return "|".join(parts)

    def phase_fingerprint(self) -> str:
        keys = ["contactor_switch", "contactor_feedback", "contactor_interlock"]
        if self.feedback_source() == "voltage":
            keys += ["voltage_l2", "voltage_l3"]
        return "|".join(str(self.entities.get(k)) for k in keys)

    def feedback_source(self) -> str | None:
        """An auxiliary contact, otherwise the charger's voltages on L2 and L3."""
        if self.entities.get("contactor_feedback"):
            return "contact"
        both = self.entities.get("voltage_l2") and self.entities.get("voltage_l3")
        return "voltage" if both else None

    def adapter_problems(self) -> list[str]:
        problems = [
            f"missing:{key}"
            for key in ("charger_enable", "charger_current", "charger_state",
                        "charger_power")
            if self.hass.states.get(self.entities.get(key) or "none.none") is None
        ]
        if self.adapter_type == ADAPTER_TOPAC:
            problems += shelly_topac.verify(self.hass, self.entities)
        return problems

    def phase_problems(self) -> list[str]:
        """Hardware requirements that no confirmation can replace."""
        problems = []
        if not self.entities.get("contactor_switch"):
            problems.append("missing:contactor_switch")
        if (source := self.feedback_source()) is None:
            problems.append("missing:contactor_feedback")
        # the interlock is optional
        keys = ["contactor_switch", "contactor_feedback", "contactor_interlock"]
        if source == "voltage":
            keys += ["voltage_l1", "voltage_l2", "voltage_l3"]
        mapped = [self.entities[k] for k in keys if self.entities.get(k)]
        if len(set(mapped)) != len(mapped):
            problems.append("feedback_not_independent")
        return problems

    def phase_tested(self) -> list[int]:
        """Positions reached in manual operation with the present contactor."""
        test = self.commissioning.get("phase_test") or {}
        same = test.get("fingerprint") == self.phase_fingerprint()
        return sorted(test.get("phases", [])) if same else []

    def _record_phase_test(self) -> None:
        if phases := self.engine.phase_tested:
            self.commissioning["phase_test"] = {
                "fingerprint": self.phase_fingerprint(),
                "phases": sorted({*self.phase_tested(), phases}),
                "recorded": dt_util.utcnow().isoformat()}

    def release(self) -> Release:
        control, reason = False, "observation_mode"
        evidence = self.commissioning.get("control")
        if evidence is None:
            reason = "commissioning_missing"
        elif evidence.get("fingerprint") != self.fingerprint():
            reason = "device_changed"
        elif self.adapter_problems():
            reason = "adapter_not_verified"
        elif self.control_active:
            control, reason = True, "released"
        # manual operation is the way to do the checks before the activation
        if self.engine.manual and not self.adapter_problems():
            control, reason = True, "released"
        phase, phase_reason = False, "phase_evidence_missing"
        phase_evidence = self.commissioning.get("phase")
        if self.phase_problems():
            phase_reason = "phase_hardware_missing"
        elif phase_evidence and (
            phase_evidence.get("fingerprint") == self.phase_fingerprint()
        ):
            phase, phase_reason = True, "released"
        elif self.engine.manual and control:
            phase, phase_reason = True, "released"  # the way to test it
        elif phase_evidence:
            phase_reason = "phase_hardware_changed"
        return Release(control, reason, phase, phase_reason)

    # -- cycle ------------------------------------------------------------

    async def _async_update_data(self) -> dict[str, Any]:
        async with self._lock:
            now = dt_util.utcnow()
            # sensors may become available only after the start of Home Assistant
            wait = FORECAST_INTERVAL if self.engine.forecast_ok else FORECAST_RETRY
            if self._forecast_at is None or now - self._forecast_at >= wait:
                self._forecast_at = now
                await self._async_update_forecasts(now)
            snap = self.adapter.snapshot(self.engine.vehicle)
            locked = self.engine.fsm.state
            commands = await run_cycle(self.engine, now, snap, self.release(), self.sink)
            self._record_phase_test()
            for record in commands:
                _LOGGER.info(
                    "Command %s value=%s reason=%s status=%s error=%s", record.type,
                    record.value, record.reason, record.status, record.error)
            if commands or locked != self.engine.fsm.state:
                await self.async_save_now()  # survive a crash during switching
            else:
                self._store.async_delay_save(self._dump, SAVE_DELAY)
            return self.build_view(now)

    def build_view(self, now: datetime) -> dict[str, Any]:
        view = self.engine.view(now)
        view.update(
            name=self.config_entry.title,
            entry_id=self.config_entry.entry_id, specs=specs_as_dict(),
            adapter={
                "type": self.adapter_type, "entities": jsonable(self.entities),
                "phase_feedback": self.feedback_source(),
                "problems": self.adapter_problems(),
                "phase_problems": self.phase_problems(),
                "phase_tested": self.phase_tested(),
                "phase_fingerprint": self.phase_fingerprint(),
                "fingerprint": self.fingerprint(),
            },
            commissioning=self.commissioning, control_active=self.control_active,
            migrated=self.legacy is not None,
        )
        return view

    # -- forecasts --------------------------------------------------------

    async def _async_update_forecasts(self, now: datetime) -> None:
        config = self.forecast_config
        planes = [
            series for entry_id in dict.fromkeys(config.get("forecast_solar") or [])
            if (series := await self._async_forecast_solar(entry_id, now))
        ]
        if entity := config.get("pv_entity"):
            planes.append(self._entity_series(entity, config.get("pv_unit", "W")))
        self.engine.pv_forecast = add_series(planes) if planes else None
        self.engine.load_forecast = None
        if (entity := config.get("load_entity")) and not config.get("load_includes_ev"):
            self.engine.load_forecast = self._entity_series(
                entity, config.get("load_unit", "W"))

    async def _async_forecast_solar(
        self, entry_id: str, now: datetime
    ) -> ForecastSeries | None:
        entry = self.hass.config_entries.async_get_entry(entry_id)
        source = getattr(entry, "runtime_data", None)
        if not self.hass.services.has_service("forecast_solar", "get_forecast"):
            return None
        try:
            response = await self.hass.services.async_call(
                "forecast_solar", "get_forecast",
                {"config_entry": entry_id, "resolution": "hourly"},
                blocking=True, return_response=True,
            )
        except (HomeAssistantError, ValueError) as err:
            _LOGGER.warning("Forecast.Solar not readable: %s", err)
            return None
        fresh = getattr(source, "last_update_success", True)
        previous = self.engine.pv_forecast.issued if self.engine.pv_forecast else None
        return parse_series(
            (response or {}).get("wh_period"), "Wh", dt_util.get_default_time_zone(),
            now if fresh else previous, "Forecast.Solar",
        )

    def _entity_series(self, entity_id: str, unit: str) -> ForecastSeries:
        """Time series from the attributes of any forecast sensor."""
        state = self.hass.states.get(entity_id)
        if state is None or state.state == "unavailable":
            return ForecastSeries(source=entity_id)
        zone = dt_util.get_default_time_zone()
        candidates = [state.attributes, *state.attributes.values()]
        for data in candidates:
            if isinstance(data, (dict, list)):
                series = parse_series(
                    dict(data) if isinstance(data, dict) else data,
                    unit, zone, state.last_reported, entity_id)
                if len(series.points) >= 2:
                    return series
        return ForecastSeries(source=entity_id)
