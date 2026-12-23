"""Everything that is waiting for a moment in time, only for the display."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from .models import CommandType
from .phase_fsm import PhaseState
from .validation import flag, number

if TYPE_CHECKING:
    from .engine import Engine


def running_timers(eng: Engine, now: datetime) -> list[dict[str, Any]]:
    """Timers by their end. ``latest``: it may also happen earlier."""
    found: list[dict[str, Any]] = []
    s, d, fsm = eng.settings, eng.decision, eng.fsm

    def add(code: str, at: datetime | None, since: datetime | None = None,
            latest: bool = False, **extra: Any) -> None:
        if at is not None and at > now:
            found.append({
                "code": code, "at": at, "latest": latest,
                "since": since if since and since < at else None, **extra})

    def after(start: datetime | None, seconds: float) -> datetime | None:
        return start + timedelta(seconds=seconds) if start else None

    if fsm.busy:
        if fsm.state is PhaseState.SETTLE:
            add("phase_settle", after(fsm.since, s.phase_settle_s), fsm.since)
        elif fsm.state in (PhaseState.SWITCH_CONTACTOR, PhaseState.VERIFY_CONTACTOR):
            add("phase_verify", after(fsm.since, s.phase_timeout_s), fsm.since, True)
        else:
            add("phase_stop", after(fsm.since, s.phase_timeout_s), fsm.since, True)
    elif d is not None:
        c, action = eng.controller, d.next_action
        since = {"start_pv": c.pv.start_since, "stop_pv": c.pv.stop_since}
        latest = action.code in ("override_end", "plan_finish")
        add(action.code, action.at, since.get(action.code), latest)
        change = d.params.get("phase_change_at")
        begun = c.up_since or c.down_since or c.idle_since or fsm.last_switch
        add("phase_change", change, begun, phases=d.params.get("phase_change_to"))
        if eng.release.phase and not change:
            add("phase_pause", fsm.next_allowed(
                eng.snapshot, s, bool(eng.manual) or eng.quick), fsm.last_switch)
        if d.endtime:
            changed = d.endtime["last_change"]
            add("endtime_hold", after(changed, s.endtime_hold_min * 60), changed)
        _commands(eng, now, add)
    return sorted(found, key=lambda timer: timer["at"])


def _commands(eng: Engine, now: datetime, add: Any) -> None:
    s, d, p = eng.settings, eng.decision, eng.pipeline
    add("conflict", p.conflict_until)
    for record in p.pending.values():
        add("ack", record.ts + timedelta(seconds=s.ack_timeout_s), record.ts, True,
            command=record.type)
    for retry in p.retries.values():
        add("retry", retry.not_before, command=retry.value[0])
    # a new current waits for the shortest interval between two commands
    actual, last = number(eng.snapshot.set_current_a), p.last_dispatch.get("set_current")
    if (eng.release.control and d and d.current_a is not None and actual is not None
            and abs(actual - d.current_a) >= 0.05 and last
            and not {"set_current"} & (p.pending.keys() | p.retries.keys())):
        gap = p.interval(s, "manual" in d.params)
        add("command_gap", last + timedelta(seconds=gap), last,
            command=CommandType.SET_CURRENT)
    last = p.last_dispatch.get("enable")
    if (eng.release.control and d and d.enable and last
            and flag(eng.snapshot.enabled) is False
            and not {"enable"} & (p.pending.keys() | p.retries.keys())):
        gap = p.interval(s, "manual" in d.params)
        add("command_gap", last + timedelta(seconds=gap), last,
            command=CommandType.ENABLE)
