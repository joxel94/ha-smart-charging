"""The only place of the integration that writes to devices."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from ..core.models import CommandRecord, CommandResult, CommandType, Release

TIMEOUT_S = 10


class HardwareCommandSink:
    """Translates commands into service calls of the mapped entities."""

    def __init__(
        self,
        hass: HomeAssistant,
        entities: dict[str, Any],
        release: Callable[[], Release],
    ) -> None:
        self._hass = hass
        self._entities = entities
        self._release = release

    async def send(self, record: CommandRecord) -> CommandResult:
        # second, independent gate: nothing leaves without a current release
        release = self._release()
        phase = record.type is CommandType.PHASE_REQUEST
        if not release.control or (phase and not release.phase):
            return CommandResult(False, error="not_released")
        key, service, data = {
            CommandType.ENABLE: ("charger_enable", "turn_on", {}),
            CommandType.DISABLE: ("charger_enable", "turn_off", {}),
            CommandType.SET_CURRENT: (
                "charger_current", "set_value", {"value": record.value}),
            CommandType.PHASE_REQUEST: (
                "contactor_switch", "turn_on" if record.value == 3 else "turn_off", {}),
        }[record.type]
        entity_id = self._entities.get(key)
        if not entity_id:
            return CommandResult(False, error="entity_missing")
        state = self._hass.states.get(entity_id)
        if state is None or state.state == "unavailable":
            return CommandResult(False, error="offline")
        try:
            async with asyncio.timeout(TIMEOUT_S):
                await self._hass.services.async_call(
                    entity_id.split(".")[0], service,
                    {"entity_id": entity_id, **data}, blocking=True,
                )
        except TimeoutError:
            return CommandResult(False, error="timeout")
        except (HomeAssistantError, ValueError) as err:
            return CommandResult(False, error=f"{type(err).__name__}: {err}"[:200])
        return CommandResult(True)
