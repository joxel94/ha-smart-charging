"""Hosts the simulation. There is no path from here to a device."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import DOMAIN
from .simulation import Simulation, SimulationError

_LOGGER = logging.getLogger(__name__)


class TestLabCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Advances the simulation once per second while it is running."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN,
                         update_interval=timedelta(seconds=1))
        self.simulation = Simulation()
        self._store: Store[dict[str, Any]] = Store(hass, 1, DOMAIN)
        self._lock = asyncio.Lock()
        self._idle_view = False

    async def async_load(self) -> None:
        if data := await self._store.async_load():
            self.simulation.custom = data.get("custom", {})
            try:
                self.simulation.apply(data["current"])
                self.simulation.scenario = data.get("scenario", "import")
            except (KeyError, TypeError, SimulationError) as err:
                _LOGGER.warning("Stored scenario not usable: %s", err)
                self.simulation.load_scenario("sunny")
        await self.simulation.evaluate()

    def _dump(self) -> dict[str, Any]:
        sim = self.simulation
        return {"custom": sim.custom, "scenario": sim.scenario,
                "current": sim.as_scenario("current")}

    async def _async_update_data(self) -> dict[str, Any]:
        sim = self.simulation
        if not sim.running:
            if not self._idle_view or self.data is None:
                self._idle_view = True
                return sim.view()
            return self.data
        async with self._lock:
            self._idle_view = False
            steps = max(1, round(sim.speed / sim.step_s))
            await sim.advance(steps, sim.step_s)
            self._store.async_delay_save(self._dump, 30)
            return sim.view()

    async def async_perform(self, action: str, data: dict[str, Any]) -> Any:
        async with self._lock:
            if action == "preview_plan":  # read only, no new state for the card
                return self.simulation.preview(data)
            result = await self.simulation.perform(action, data)
            self._store.async_delay_save(self._dump, 5)
            self.async_set_updated_data(self.simulation.view())
            return result
