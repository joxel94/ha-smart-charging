"""Safe state machine for the external L2/L3 contactor (L1 stays connected).

An independent electrical interlock is optional. Without one, the verified stop
of charging is the only protection against switching under load.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from .models import ChargerState, Reading, Snapshot
from .settings import Settings
from .validation import flag, is_stale, number

IDLE_POWER_W = 50.0
IDLE_CURRENT_A = 0.5
LIVE_VOLTAGE_V = 180.0
DEAD_VOLTAGE_V = 50.0


class PhaseState(StrEnum):
    IDLE = "idle"
    STOP_REQUESTED = "stop_requested"
    WAIT_STOP = "wait_stop"
    VERIFY_HARDWARE_SAFE = "verify_hardware_safe"
    SWITCH_CONTACTOR = "switch_contactor"
    VERIFY_CONTACTOR = "verify_contactor"
    SETTLE = "settle"
    RESUME = "resume"
    FAULT_LOCKOUT = "fault_lockout"


def feedback_phases(snap: Snapshot) -> int | None:
    closed = flag(snap.contactor_feedback)
    return None if closed is None else (3 if closed else 1)


def voltage_feedback(l2: Reading, l3: Reading) -> Reading:
    """Contactor position from the charger's voltages, if there is no contact.

    Both phases have to agree, the older of the two values sets the age.
    """
    if not l2.configured or not l3.configured:
        return Reading()
    if l2.error or l3.error or l2.updated is None or l3.updated is None:
        return Reading(None, None, l2.error or l3.error or "invalid")
    updated = min(l2.updated, l3.updated)
    volts = [number(l2), number(l3)]
    if all(v is not None and v >= LIVE_VOLTAGE_V for v in volts):
        return Reading.ok(True, updated)
    if all(v is not None and v <= DEAD_VOLTAGE_V for v in volts):
        return Reading.ok(False, updated)
    return Reading(None, updated, "implausible")


def feedback_fresh(
    snap: Snapshot, now: datetime, max_age_s: float, after: datetime | None = None
) -> bool:
    """Voltages must be recent, and measured after the contactor was switched.

    A contact reports only its changes, so its age says nothing.
    """
    if not snap.feedback_from_voltage:
        return True
    reading = snap.contactor_feedback
    if reading.updated is None or is_stale(reading, now, max_age_s):
        return False
    return after is None or reading.updated > after


def interlock_released(snap: Snapshot) -> bool | None:
    """A mapped interlock must release. None: mapped but without a valid value."""
    return flag(snap.interlock_ok) if snap.interlock_ok.configured else True


def is_stopped(snap: Snapshot, now: datetime, max_age_s: float) -> bool:
    """Charging has verifiably stopped. 0 W alone is not sufficient."""
    if flag(snap.enabled) is not False or snap.charger_state.error is not None:
        return False
    if snap.charger_state.value == ChargerState.CHARGING:
        return False
    power = number(snap.power_w, now, max_age_s)
    if power is None or power >= IDLE_POWER_W:
        return False
    for reading in (snap.current_l1, snap.current_l2, snap.current_l3):
        if reading.configured:
            amps = number(reading, now, max_age_s)
            if amps is None or abs(amps) >= IDLE_CURRENT_A:
                return False
    return True


def voltages_plausible(snap: Snapshot, phases: int) -> bool:
    """Additional plausibility only, never a safety proof."""
    for reading in (snap.voltage_l2, snap.voltage_l3):
        if not reading.configured:
            continue
        volts = number(reading)
        if volts is None:
            return False
        if phases == 3 and volts < LIVE_VOLTAGE_V:
            return False
        if phases == 1 and volts > DEAD_VOLTAGE_V:
            return False
    return True


@dataclass(slots=True)
class PhaseSwitch:
    state: PhaseState = PhaseState.IDLE
    target: int | None = None
    since: datetime | None = None
    last_switch: datetime | None = None
    position: int | None = None
    fault: str | None = None
    fault_at: datetime | None = None
    mismatch_since: datetime | None = None

    @property
    def busy(self) -> bool:
        return self.state not in (PhaseState.IDLE, PhaseState.FAULT_LOCKOUT)

    @property
    def switching(self) -> bool:
        """The contactor was commanded and its new position is not verified yet."""
        return self.busy and self.state not in (
            PhaseState.STOP_REQUESTED, PhaseState.WAIT_STOP,
            PhaseState.VERIFY_HARDWARE_SAFE)

    @property
    def locked(self) -> bool:
        return self.state is PhaseState.FAULT_LOCKOUT

    def _go(self, state: PhaseState, now: datetime) -> None:
        self.state = state
        self.since = now

    def lock(self, reason: str, now: datetime) -> None:
        if not self.locked:
            self.fault, self.fault_at = reason, now
            self._go(PhaseState.FAULT_LOCKOUT, now)

    def next_allowed(
        self, snap: Snapshot, settings: Settings, resting: bool = False
    ) -> datetime | None:
        """End of the pause after the last change; short while not charging."""
        if self.last_switch is None:
            return None
        idle = resting or flag(snap.enabled) is False
        return self.last_switch + timedelta(
            seconds=settings.phase_idle_interval_s if idle
            else settings.phase_min_interval_s)

    def can_request(
        self, now: datetime, snap: Snapshot, settings: Settings, resting: bool = False
    ) -> bool:
        """Preconditions that keep an unverifiable switch from even starting."""
        if self.state is not PhaseState.IDLE:
            return False
        allowed = self.next_allowed(snap, settings, resting)
        if allowed and now < allowed:
            return False
        return (
            feedback_phases(snap) is not None
            and feedback_fresh(snap, now, settings.max_measurement_age_s)
            and interlock_released(snap) is not None
            and number(snap.power_w, now, settings.max_measurement_age_s) is not None
        )

    def request(self, target: int, now: datetime) -> None:
        self.target = target
        self._go(PhaseState.STOP_REQUESTED, now)

    def cancel(self, now: datetime) -> None:
        """Give up a change as long as the contactor was not commanded."""
        if self.busy and not self.switching:
            self.target = None
            self._go(PhaseState.IDLE, now)

    def restore_after_restart(self, now: datetime) -> None:
        if self.busy:
            self.lock("restart_during_switch", now)

    def acknowledge(self, snap: Snapshot, now: datetime) -> str | None:
        """Leave the lockout after inspection. Returns a refusal code or None."""
        if not self.locked:
            return "no_fault"
        if snap.contactor_feedback.configured:
            position = feedback_phases(snap)
            if position is None:
                return "feedback_missing"
            if not voltages_plausible(snap, position):
                return "voltage_implausible"
            self.position = position
        self.fault = self.fault_at = self.target = self.mismatch_since = None
        self.last_switch = now
        self._go(PhaseState.IDLE, now)
        return None

    def supervise(self, now: datetime, snap: Snapshot, settings: Settings) -> None:
        """Detect contactor movement or loss of feedback outside a switch."""
        if self.state is not PhaseState.IDLE:
            return
        position = feedback_phases(snap)
        if self.position is None:
            self.position = position
            return
        if position == self.position and voltages_plausible(snap, position):
            self.mismatch_since = None
            return
        self.mismatch_since = self.mismatch_since or now
        elapsed = (now - self.mismatch_since).total_seconds()
        if elapsed >= settings.phase_settle_s:
            self.lock(
                "feedback_lost" if position is None else "contactor_unexpected", now
            )

    def step(self, now: datetime, snap: Snapshot, settings: Settings) -> int | None:
        """Advance one cycle. Returns the contactor target when it must switch."""
        if not self.busy or self.since is None or self.target is None:
            return None
        elapsed = (now - self.since).total_seconds()
        timeout = elapsed > settings.phase_timeout_s
        stopped = is_stopped(snap, now, settings.max_measurement_age_s)

        if self.state is PhaseState.STOP_REQUESTED:
            self._go(PhaseState.WAIT_STOP, now)
        elif self.state is PhaseState.WAIT_STOP:
            if stopped:
                self._go(PhaseState.VERIFY_HARDWARE_SAFE, now)
            elif timeout:
                self.lock("stop_timeout", now)
        elif self.state is PhaseState.VERIFY_HARDWARE_SAFE:
            if not stopped:
                self.lock("current_after_stop", now)
            elif feedback_phases(snap) is None:
                self.lock("feedback_missing", now)
            elif not feedback_fresh(snap, now, settings.max_measurement_age_s):
                if timeout:
                    self.lock("feedback_stale", now)
            elif interlock_released(snap):
                self._go(PhaseState.SWITCH_CONTACTOR, now)
                self.last_switch = now
                return self.target
            elif timeout:
                self.lock("interlock_missing", now)
        elif self.state in (PhaseState.SWITCH_CONTACTOR, PhaseState.VERIFY_CONTACTOR):
            if not stopped or not interlock_released(snap):
                self.lock("unsafe_during_switch", now)
            elif (
                feedback_phases(snap) == self.target
                and voltages_plausible(snap, self.target)
                and feedback_fresh(
                    snap, now, settings.max_measurement_age_s, self.last_switch)
            ):
                self._go(PhaseState.SETTLE, now)
            elif timeout:
                age = settings.max_measurement_age_s
                if not feedback_fresh(snap, now, age, self.last_switch):
                    self.lock("feedback_stale", now)
                elif feedback_phases(snap) != self.target:
                    self.lock("contactor_stuck", now)
                else:
                    self.lock("voltage_implausible", now)
            elif self.state is PhaseState.SWITCH_CONTACTOR:
                # keep `since`: the timeout covers switching and verification
                self.state = PhaseState.VERIFY_CONTACTOR
        elif self.state is PhaseState.SETTLE:
            if (
                not stopped
                or feedback_phases(snap) != self.target
                or not voltages_plausible(snap, self.target)
            ):
                self.lock("unstable_after_switch", now)
            elif elapsed >= settings.phase_settle_s:
                self._go(PhaseState.RESUME, now)
        elif self.state is PhaseState.RESUME:
            self.position, self.target = self.target, None
            self._go(PhaseState.IDLE, now)
        return None

    def load(self, data: dict[str, Any]) -> None:
        for key in ("since", "last_switch", "fault_at"):
            raw = data.get(key)
            setattr(self, key, datetime.fromisoformat(raw) if raw else None)
        self.state = PhaseState(data.get("state", "idle"))
        self.target = data.get("target")
        self.position = data.get("position")
        self.fault = data.get("fault")
