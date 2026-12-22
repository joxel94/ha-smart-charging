"""Command sink of the Test Lab. It only ever talks to the simulation."""

from __future__ import annotations

from typing import TYPE_CHECKING

from custom_components.ha_smart_charging.core.models import CommandRecord, CommandResult

if TYPE_CHECKING:
    from .simulation import Simulation


class DryRunCommandSink:
    """Records what would have been sent and feeds the simulated plant."""

    def __init__(self, simulation: Simulation) -> None:
        self._simulation = simulation

    async def send(self, record: CommandRecord) -> CommandResult:
        mode = self._simulation.inputs["ack_mode"]
        if mode == "offline":
            return CommandResult(False, dry_run=True, error="offline")
        if mode == "error":
            return CommandResult(False, dry_run=True, error="simulated_error")
        if mode == "ok":
            self._simulation.schedule_response(record.type.value, record.value)
        return CommandResult(True, dry_run=True)  # "timeout": accepted, no reaction
