"""Tiny closed-loop charger model with a recording sink."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from custom_components.ha_smart_charging.core.engine import Engine, run_cycle
from custom_components.ha_smart_charging.core.forecast import build_series
from custom_components.ha_smart_charging.core.models import (
    CommandRecord,
    CommandResult,
    CommandType,
    Mode,
    Reading,
    Release,
    Snapshot,
    VehicleProfile,
)
from custom_components.ha_smart_charging.core.phase_fsm import voltage_feedback
from custom_components.ha_smart_charging.core.settings import Settings

T0 = datetime(2026, 6, 15, 8, 0, tzinfo=UTC)


class Plant:
    """Reacts to commands like a charger with vehicle and contactor."""

    def __init__(self, **settings) -> None:
        self.now = T0
        self.eng = Engine("cp1", Settings(settings))
        self.eng.mode = Mode.SMART
        self.eng.save_vehicle(VehicleProfile("car", "Car", capacity_kwh=60))
        self.release = Release(True, "", False, "phase_evidence_missing")
        self.pv, self.house = 0.0, 300.0
        self.plugged, self.enabled, self.amps = True, False, 6.0
        self.phases, self.contactor = 3, None
        self.interlock: bool | None = True  # None: not mapped
        self.contact = True  # auxiliary contact, otherwise the voltages count
        self.volts_ts = None  # set: the voltages are no longer updated
        self.volts = None
        self.soc: float | None = 50.0
        self.kwh = 0.0
        self.car_efficiency = 1.0
        self.sent: list[CommandRecord] = []
        self.accept, self.react = True, True
        self.stuck = False
        self.override: dict[str, Reading] = {}
        self.enabled_ts = self.amps_ts = self.contactor_ts = T0

    @property
    def power(self) -> float:
        if not (self.enabled and self.plugged):
            return 0.0
        return self.amps * 230 * self.phases * self.car_efficiency

    async def send(self, record: CommandRecord) -> CommandResult:
        self.sent.append(record)
        if not self.accept:
            return CommandResult(False, error="offline")
        if self.react:
            if record.type is CommandType.SET_CURRENT:
                self.amps, self.amps_ts = float(record.value), self.now
            elif record.type is CommandType.PHASE_REQUEST:
                if not self.stuck:
                    self.phases = record.value
                    self.contactor, self.contactor_ts = record.value == 3, self.now
            else:
                self.enabled = record.type is CommandType.ENABLE
                self.enabled_ts = self.now
        return CommandResult(True)

    def snapshot(self) -> Snapshot:
        ok, now = Reading.ok, self.now
        state = "free" if not self.plugged else "charging" if self.power else "connected"
        snap = Snapshot(
            grid_w=ok(self.house + self.power - self.pv, now), pv_w=ok(self.pv, now),
            charger_state=ok(state, now), enabled=ok(self.enabled, self.enabled_ts),
            set_current_a=ok(self.amps, self.amps_ts), power_w=ok(self.power, now),
            session_kwh=ok(self.kwh, now),
        )
        if self.soc is not None:
            snap.soc = ok(self.soc, now)
        if self.contactor is not None:
            snap.contactor_feedback = ok(self.contactor, self.contactor_ts)
            if self.interlock is not None:
                snap.interlock_ok = ok(self.interlock, now)
            volts = 230.0 if self.contactor else 0.0
            if self.volts_ts is None:
                self.volts = ok(volts, now)
            snap.voltage_l2 = snap.voltage_l3 = self.volts
            if not self.contact:
                snap.contactor_feedback = voltage_feedback(
                    snap.voltage_l2, snap.voltage_l3)
                snap.feedback_from_voltage = True
        for key, value in self.override.items():
            setattr(snap, key, value)
        return snap

    async def run(self, seconds: float, dt: float = 10) -> None:
        end = self.now + timedelta(seconds=seconds)
        while self.now < end:
            await run_cycle(self.eng, self.now, self.snapshot(), self.release, self)
            self.now += timedelta(seconds=dt)
            energy = self.power * dt / 3_600_000
            self.kwh += energy
            if self.soc is not None:
                self.soc = min(100, self.soc + energy * 0.9 / 60 * 100)

    @property
    def d(self):
        return self.eng.decision

    def types(self) -> list[str]:
        return [r.type.value for r in self.sent]

    def forecast(self, hourly: dict[int, float], source: str = "pv"):
        """Hourly watts relative to T0."""
        pairs = [(T0 + timedelta(hours=h), w) for h, w in hourly.items()]
        return build_series(pairs, "W", UTC, self.now, source)
