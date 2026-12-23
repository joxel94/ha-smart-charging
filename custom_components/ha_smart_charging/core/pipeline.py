"""Command life cycle: intent, safety check, release, dispatch, confirmation."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol

from .models import (
    ChargerState,
    CommandIntent,
    CommandRecord,
    CommandResult,
    CommandStatus,
    CommandType,
    ControlDecision,
    Release,
    Snapshot,
    from_dict,
    jsonable,
)
from .settings import Settings
from .validation import ChargerCapabilities, flag, number

JOURNAL_SIZE = 500
MANUAL_INTERVAL_S = 5  # single commands of the user need no long pause


class CommandSink(Protocol):
    """Only way out of the engine. Implemented by the hardware sink."""

    async def send(self, record: CommandRecord) -> CommandResult: ...


def _channel(kind: CommandType) -> str:
    return "enable" if kind in (CommandType.ENABLE, CommandType.DISABLE) else kind.value


@dataclass(slots=True)
class _Retry:
    value: Any
    count: int
    not_before: datetime


@dataclass
class CommandPipeline:
    charge_point: str
    journal: list[CommandRecord] = field(default_factory=list)
    next_id: int = 1
    pending: dict[str, CommandRecord] = field(default_factory=dict)
    last_dispatch: dict[str, datetime] = field(default_factory=dict)
    suppressed: dict[str, tuple[Any, ...]] = field(default_factory=dict)
    retries: dict[str, _Retry] = field(default_factory=dict)
    confirmed: dict[str, Any] = field(default_factory=dict)
    follow_up: list[CommandRecord] = field(default_factory=list)
    conflicts: list[datetime] = field(default_factory=list)
    conflict_until: datetime | None = None

    def invalidate(self) -> None:
        """Forget open expectations, e.g. after a vehicle change."""
        self.pending.clear()
        self.retries.clear()
        self.suppressed.clear()
        self.confirmed.clear()

    @property
    def adapter_fault(self) -> bool:
        return any(r.count >= 100 for r in self.retries.values())

    # -- confirmation -----------------------------------------------------

    def reconcile(self, now: datetime, snap: Snapshot, settings: Settings) -> None:
        """Compare open commands with real read-back values."""
        for channel, record in list(self.pending.items()):
            if _matches(record, snap):
                record.status = CommandStatus.ACKNOWLEDGED
                record.updated = now
                self.confirmed[channel] = _readback(channel, snap)
                self.retries.pop(channel, None)
                self.follow_up.append(record)
                del self.pending[channel]
            elif (now - record.ts).total_seconds() > settings.ack_timeout_s:
                del self.pending[channel]
                self._failed(record, "ack_timeout", now, settings)
        for record in list(self.follow_up):
            if record.updated and (now - record.updated).total_seconds() >= 10:
                record.measured = {
                    "power_w": number(snap.power_w),
                    "set_current_a": number(snap.set_current_a),
                    "enabled": flag(snap.enabled),
                    "charger_state": jsonable(snap.charger_state.value),
                }
                self.follow_up.remove(record)
        self._detect_conflicts(now, snap)

    def _detect_conflicts(self, now: datetime, snap: Snapshot) -> None:
        for channel, expected in list(self.confirmed.items()):
            actual = _readback(channel, snap)
            if channel in self.pending or actual is None or actual == expected:
                continue
            del self.confirmed[channel]
            # the charger itself clears its enable flag when a session ends
            if channel == "enable" and snap.charger_state.value in (
                ChargerState.FREE, ChargerState.COMPLETED,
                ChargerState.PAUSED_VEHICLE, ChargerState.FAULT,
            ):
                continue
            window = timedelta(minutes=10)
            self.conflicts = [t for t in self.conflicts if now - t < window]
            self.conflicts.append(now)
            if len(self.conflicts) >= 3:
                self.conflict_until = now + timedelta(minutes=5)
                self.conflicts.clear()

    def _failed(
        self, record: CommandRecord, error: str, now: datetime, settings: Settings
    ) -> None:
        record.status = CommandStatus.FAILED
        record.error = error
        record.updated = now
        channel = _channel(record.type)
        count = record.attempt
        wait = settings.min_command_interval_s
        if count > settings.max_retries:
            count, wait = 100, 300  # give up for a while, reported as adapter fault
        if record.type is CommandType.DISABLE:
            wait = min(wait, 60)  # stopping is always attempted again
        self.retries[channel] = _Retry(
            (record.type, record.value), count, now + timedelta(seconds=wait)
        )

    # -- planning ---------------------------------------------------------

    def plan(
        self,
        now: datetime,
        decision: ControlDecision,
        snap: Snapshot,
        settings: Settings,
        cap: ChargerCapabilities,
        release: Release,
        *,
        locked: bool,
        contactor: int | None,
        phase_wish: int | None,
    ) -> list[CommandRecord]:
        """Create the records which have to be handed to the sink now."""
        out: list[CommandRecord] = []
        for intent in _intents(decision, snap, contactor, phase_wish):
            record = self._admit(
                now, intent, decision, settings, cap, release, locked=locked
            )
            if record is not None:
                out.append(record)
        return out

    def _admit(
        self,
        now: datetime,
        intent: CommandIntent,
        decision: ControlDecision,
        settings: Settings,
        cap: ChargerCapabilities,
        release: Release,
        *,
        locked: bool,
    ) -> CommandRecord | None:
        channel = _channel(intent.type)
        waiting = self.pending.get(channel)
        if waiting and (waiting.type, waiting.value) == (intent.type, intent.value):
            return None
        stopping = intent.type is CommandType.DISABLE
        if waiting and not stopping:
            return None
        attempt = 1
        if retry := self.retries.get(channel):
            if retry.value == (intent.type, intent.value):
                if now < retry.not_before:
                    return None
                attempt = 1 if retry.count >= 100 else retry.count + 1
            else:
                del self.retries[channel]
        error = self._refusal(now, intent, cap, release, locked=locked)
        last = self.last_dispatch.get(channel)
        manual = "manual" in decision.params
        interval = self.interval(settings, manual)
        if (
            not stopping
            and intent.type is not CommandType.PHASE_REQUEST
            and last
            and (now - last).total_seconds() < interval
        ):
            return None
        if error:
            key = (intent.type, intent.value, error)
            if self.suppressed.get(channel) == key:
                return None
            self.suppressed[channel] = key
        else:
            self.suppressed.pop(channel, None)
        record = CommandRecord(
            id=self.next_id, ts=now, charge_point=self.charge_point,
            vehicle_id=decision.vehicle_id, source="manual" if manual else "controller",
            mode=decision.mode.value, type=intent.type, value=intent.value,
            unit=intent.unit, phases=decision.phases_active, reason=intent.reason,
            attempt=attempt,
        )
        self.next_id += 1
        self.journal.append(record)
        del self.journal[:-JOURNAL_SIZE]
        self.last_dispatch[channel] = now
        if error:
            record.status, record.error = CommandStatus.SUPPRESSED, error
            return None
        return record

    @staticmethod
    def interval(settings: Settings, manual: bool) -> float:
        """Shortest time between two commands of one kind."""
        shortest = float(settings.min_command_interval_s)
        return min(shortest, MANUAL_INTERVAL_S) if manual else shortest

    def _refusal(
        self,
        now: datetime,
        intent: CommandIntent,
        cap: ChargerCapabilities,
        release: Release,
        *,
        locked: bool,
    ) -> str | None:
        """Final safety check, independent of the controller's own logic."""
        if not release.control:
            return release.control_reason
        if intent.type is CommandType.DISABLE:
            return None
        if locked:
            return "safety_lockout"
        if self.conflict_until and now < self.conflict_until:
            return "external_conflict"
        if intent.type is CommandType.SET_CURRENT and (
            intent.value is None or not cap.is_valid(float(intent.value))
        ):
            return "invalid_current"
        if intent.type is CommandType.PHASE_REQUEST and not release.phase:
            return release.phase_reason
        return None

    def dispatched(
        self,
        record: CommandRecord,
        result: CommandResult,
        now: datetime,
        settings: Settings,
    ) -> None:
        """Store the sink's answer."""
        record.updated = now
        if result.ok:
            record.status = CommandStatus.SENT
            self.pending[_channel(record.type)] = record
        else:
            self._failed(record, result.error or "send_failed", now, settings)

    # -- persistence ------------------------------------------------------

    def load_journal(self, items: list[dict[str, Any]]) -> None:
        for item in items[-JOURNAL_SIZE:]:
            record = from_dict(CommandRecord, item)
            record.type = CommandType(record.type)
            record.status = CommandStatus(record.status)
            if record.status in (CommandStatus.SENT, CommandStatus.CALCULATED):
                # the answer was lost in the restart: never claim a confirmation
                record.status, record.error = CommandStatus.FAILED, "restart"
            self.journal.append(record)
        if self.journal:
            self.next_id = max(r.id for r in self.journal) + 1


def _readback(channel: str, snap: Snapshot) -> Any:
    if channel == "enable":
        return flag(snap.enabled)
    if channel == "set_current":
        return number(snap.set_current_a)
    return flag(snap.contactor_feedback)


def _matches(record: CommandRecord, snap: Snapshot) -> bool:
    channel = _channel(record.type)
    reading = {
        "enable": snap.enabled, "set_current": snap.set_current_a,
    }.get(channel, snap.contactor_feedback)
    if reading.updated is None or reading.updated < record.ts:
        return False
    actual = _readback(channel, snap)
    if channel == "enable":
        return actual is (record.type is CommandType.ENABLE)
    if channel == "set_current":
        return actual is not None and abs(actual - float(record.value or 0)) < 0.05
    return actual is (record.value == 3)


def _intents(
    decision: ControlDecision,
    snap: Snapshot,
    contactor: int | None,
    phase_wish: int | None,
) -> list[CommandIntent]:
    intents: list[CommandIntent] = []
    if decision.enable is False and flag(snap.enabled) is True:
        intents.append(CommandIntent(CommandType.DISABLE, None, None, decision.reason))
    if decision.current_a is not None:
        actual = number(snap.set_current_a)
        if actual is None or abs(actual - decision.current_a) >= 0.05:
            intents.append(
                CommandIntent(
                    CommandType.SET_CURRENT, decision.current_a, "A", decision.reason
                )
            )
        # Enable only once a current within the target is confirmed, so the
        # vehicle never starts with an old higher limit.
        if decision.enable and flag(snap.enabled) is not True and (
            actual is not None and actual <= decision.current_a + 0.05
        ):
            intents.append(
                CommandIntent(CommandType.ENABLE, None, None, decision.reason)
            )
    if contactor is not None:
        intents.append(
            CommandIntent(CommandType.PHASE_REQUEST, contactor, "P", "phase_switch")
        )
    elif phase_wish is not None:
        intents.append(
            CommandIntent(CommandType.PHASE_REQUEST, phase_wish, "P", "phase_wish")
        )
    return intents
