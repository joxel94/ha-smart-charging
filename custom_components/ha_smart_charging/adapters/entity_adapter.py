"""Reads mapped Home Assistant entities into a normalised snapshot."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State

from ..core.models import ChargerState, Reading, Snapshot, VehicleProfile
from ..core.phase_fsm import voltage_feedback
from ..core.validation import finite, to_kwh, to_watts

# state keys of the official Shelly integration (role "work_state")
TOPAC_STATES = {
    "charger_free": ChargerState.FREE,
    "charger_insert": ChargerState.CONNECTED,
    "charger_charging": ChargerState.CHARGING,
    "charger_pause": ChargerState.PAUSED_CHARGER,
    "charger_wait": ChargerState.PAUSED_VEHICLE,
    "charger_end": ChargerState.COMPLETED,
    "charger_fault": ChargerState.FAULT,
    "charger_free_fault": ChargerState.FAULT,
}
GENERIC_STATES = {
    **{state.value: state for state in ChargerState},
    **TOPAC_STATES,
    "disconnected": ChargerState.FREE, "available": ChargerState.FREE,
    "a": ChargerState.FREE, "b": ChargerState.CONNECTED, "c": ChargerState.CHARGING,
    "ready": ChargerState.CONNECTED, "plugged": ChargerState.CONNECTED,
    "paused": ChargerState.PAUSED_CHARGER, "complete": ChargerState.COMPLETED,
    "finished": ChargerState.COMPLETED, "error": ChargerState.FAULT,
}


class EntityAdapter:
    """Pure reader. This class has no way of writing to a device."""

    def __init__(
        self, hass: HomeAssistant, entities: dict[str, Any], topac: bool
    ) -> None:
        self.hass = hass
        self.entities = entities
        self.states = TOPAC_STATES if topac else GENERIC_STATES

    def _state(self, entity_id: str | None) -> tuple[State | None, Reading]:
        if not entity_id:
            return None, Reading()
        state = self.hass.states.get(entity_id)
        if state is None:
            return None, Reading(None, None, "missing")
        if state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return None, Reading(None, state.last_reported, state.state)
        return state, Reading.ok(state.state, state.last_reported)

    def number(self, entity_id: str | None, kind: str | None = None) -> Reading:
        state, reading = self._state(entity_id)
        if state is None:
            return reading
        if (value := finite(state.state)) is None:
            reading.value, reading.error = None, "nan"
            return reading
        unit = state.attributes.get("unit_of_measurement")
        try:
            if kind == "power":
                value = to_watts(value, unit)
            elif kind == "energy":
                value = to_kwh(value, unit)
        except ValueError:
            reading.value, reading.error = None, "unit"
            return reading
        reading.value = value
        return reading

    def boolean(self, entity_id: str | None) -> Reading:
        state, reading = self._state(entity_id)
        if state is not None:
            if state.state in ("on", "off"):
                reading.value = state.state == "on"
            else:
                reading.value, reading.error = None, "invalid"
        return reading

    def _charger_state(self) -> Reading:
        state, reading = self._state(self.entities.get("charger_state"))
        if state is not None:
            mapped = self.states.get(state.state.lower())
            reading.value = mapped
            if mapped is None:
                reading.error = "unmapped_state"
        return reading

    def _grid(self) -> Reading:
        e = self.entities
        if e.get("grid_power"):
            reading = self.number(e["grid_power"], "power")
            if reading.error is None and e.get("grid_invert"):
                reading.value = -reading.value
            return reading
        if not (e.get("grid_import") and e.get("grid_export")):
            return Reading()
        imported = self.number(e["grid_import"], "power")
        exported = self.number(e["grid_export"], "power")
        return _combine([imported, exported], (1, -1))

    def _sum(self, entity_ids: list[str] | str | None) -> Reading:
        if isinstance(entity_ids, str):
            entity_ids = [entity_ids]
        # each source counts once, even if it was selected twice
        readings = [self.number(e, "power") for e in dict.fromkeys(entity_ids or [])]
        return _combine(readings, (1,) * len(readings)) if readings else Reading()

    def snapshot(self, vehicle: VehicleProfile | None) -> Snapshot:
        e = self.entities
        snap = Snapshot(
            grid_w=self._grid(),
            pv_w=self._sum(e.get("pv_power")),
            house_w=self.number(e.get("house_power"), "power"),
            charger_state=self._charger_state(),
            vehicle_connected=self.boolean(e.get("vehicle_connected")),
            enabled=self.boolean(e.get("charger_enable")),
            set_current_a=self.number(e.get("charger_current")),
            power_w=self.number(e.get("charger_power"), "power"),
            session_kwh=self.number(e.get("session_energy"), "energy"),
            contactor_feedback=self.boolean(e.get("contactor_feedback")),
            interlock_ok=self.boolean(e.get("contactor_interlock")),
        )
        for phase in ("l1", "l2", "l3"):
            for kind in ("voltage", "current"):
                key = f"{kind}_{phase}"
                setattr(snap, key, self.number(e.get(key)))
        if e.get("contactor_switch") and not e.get("contactor_feedback"):
            snap.contactor_feedback = voltage_feedback(snap.voltage_l2, snap.voltage_l3)
            snap.feedback_from_voltage = snap.contactor_feedback.configured
        if vehicle:
            snap.soc = self.number(vehicle.soc_entity)
            snap.vehicle_limit_soc = self.number(vehicle.limit_entity)
            snap.range_km = self.number(vehicle.range_entity)
        if state := self.hass.states.get(e.get("charger_current") or "none.none"):
            snap.hw_min_current_a = finite(state.attributes.get("min"))
            snap.hw_max_current_a = finite(state.attributes.get("max"))
            snap.hw_current_step_a = finite(state.attributes.get("step"))
        return snap


def _combine(readings: list[Reading], signs: tuple[int, ...]) -> Reading:
    for reading in readings:
        if reading.error:
            return Reading(None, reading.updated, reading.error)
    times: list[datetime] = [r.updated for r in readings if r.updated]
    total = sum(r.value * sign for r, sign in zip(readings, signs, strict=True))
    return Reading.ok(total, min(times))
