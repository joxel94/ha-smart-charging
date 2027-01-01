"""Both integrations in a real Home Assistant core."""

import asyncio
import json
import pathlib
import re
from datetime import timedelta
from types import SimpleNamespace

import pytest
import voluptuous as vol
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.ha_smart_charging import coordinator as coordinator_module
from custom_components.ha_smart_charging.adapters import shelly_topac
from custom_components.ha_smart_charging.card import CARD_URL, frontend_hash
from custom_components.ha_smart_charging.core.models import (
    CommandRecord,
    CommandType,
)
from custom_components.ha_smart_charging.storage import migrate_v1
from custom_components.ha_smart_charging.websocket import ws_subscribe

from .conftest import boot


def device_calls(hass) -> list:
    """Every write access to one of the mapped helper entities."""
    calls = []

    def listen(event) -> None:
        if event.data["domain"] in ("input_boolean", "input_number", "switch", "number"):
            calls.append((event.data["service"], event.data["service_data"]))

    hass.bus.async_listen("call_service", listen)
    return calls


async def test_setup_entities_and_observation_mode(ha):
    entry = await ha.setup_product()
    hass, calls = ha.hass, device_calls(ha.hass)
    registry = er.async_get(hass)
    entities = er.async_entries_for_config_entry(registry, entry.entry_id)
    assert len(entities) >= 27
    for name in ("charged_pv", "charged_grid"):
        entity = next(e for e in entities if e.unique_id.endswith(name))
        state = hass.states.get(entity.entity_id)
        assert float(state.state) == 0
        assert state.attributes["state_class"] == "total_increasing"
        assert state.attributes["unit_of_measurement"] == "kWh"
    for entity in entities:
        assert hass.states.get(entity.entity_id) is not None, entity.entity_id
    await ha.call("set_mode", mode="fast")
    view = entry.runtime_data.data
    assert view["decision"]["enable"] is True and view["release"]["control"] is False
    assert {r["status"] for r in view["journal"]} == {"suppressed"}
    assert not calls
    json.dumps(view)


async def test_abandoned_setup_does_not_block_a_new_one(ha):
    charger = {"charger_enable": "input_boolean.enable",
               "charger_current": "input_number.current",
               "charger_state": "input_select.state", "charger_power": "sensor.wallbox"}
    start = {"name": "Alt", "adapter": "generic"}
    left = await ha.flow("ha_smart_charging", start, charger)
    assert left["step_id"] == "grid"
    await ha.setup_product()
    assert not ha.hass.config_entries.flow.async_progress()
    again = await ha.flow("ha_smart_charging", start, charger)
    assert again["type"] == "abort" and again["reason"] == "already_configured"
    assert len(ha.hass.config_entries.async_entries("ha_smart_charging")) == 1


async def test_card_is_one_current_dashboard_resource(ha, folder):
    resources = ha.hass.data["lovelace"].resources
    await resources.async_create_item({"res_type": "module", "url": "/local/other.js"})
    for old in ("aaa", "bbb"):
        await resources.async_create_item({
            "res_type": "module",
            "url": f"/ha_smart_charging_static/{old}/ha-smart-charging-card.js"})
    entry = await ha.setup_product()
    urls = ["/local/other.js", ha.hass.data[CARD_URL]]
    assert [r["url"] for r in resources.async_items()] == urls
    await ha.hass.config_entries.async_reload(entry.entry_id)
    assert [r["url"] for r in resources.async_items()] == urls
    await ha.hass.config_entries.async_remove(entry.entry_id)
    assert [r["url"] for r in resources.async_items()] == urls[:1]
    await ha.setup_product()
    assert [r["url"] for r in resources.async_items()] == urls


async def test_control_needs_commissioning(ha):
    entry = await ha.setup_product()
    with pytest.raises(ServiceValidationError):
        await ha.call("set_control", active=True)
    with pytest.raises(vol.Invalid):
        await ha.call("activate_control", limits_checked=False, stop_checked=True,
                      readback_checked=True)
    assert not entry.runtime_data.release().control
    await ha.commission()
    await ha.call("set_control", active=False)
    assert entry.runtime_data.release().control_reason == "observation_mode"
    await ha.call("set_control", active=True)
    calls = device_calls(ha.hass)
    await ha.call("set_mode", mode="fast")
    await entry.runtime_data.async_refresh()
    assert ha.hass.states.get("input_boolean.enable").state == "on"
    assert float(ha.hass.states.get("input_number.current").state) == 16
    # the listener runs in threads, only the journal keeps the order
    assert {c[0] for c in calls} == {"set_value", "turn_on"}
    await entry.runtime_data.async_refresh()
    journal = entry.runtime_data.data["journal"]
    assert [r["type"] for r in journal] == ["set_current", "enable"]
    assert {r["status"] for r in journal} == {"acknowledged"}
    await ha.call("set_mode", mode="off")
    assert ha.hass.states.get("input_boolean.enable").state == "off"


async def test_manual_operation_before_the_activation(ha):
    entry = await ha.setup_product()
    c = entry.runtime_data
    with pytest.raises(ServiceValidationError):
        await ha.call("set_manual", enable=True)
    await ha.call("start_manual")
    assert c.release().control and not c.control_active
    calls = device_calls(ha.hass)
    await c.async_refresh()
    assert not calls
    await ha.call("set_manual", current_a=10)
    assert float(ha.hass.states.get("input_number.current").state) == 10
    assert ha.hass.states.get("input_boolean.enable").state == "off"
    with pytest.raises(ServiceValidationError):
        await ha.call("set_manual", phases=3)
    await ha.call("set_manual", enable=True)
    assert ha.hass.states.get("input_boolean.enable").state == "on"
    assert ha.hass.states.get("sensor.garage_status").state == "manual"
    await ha.call("end_manual")
    assert ha.hass.states.get("input_boolean.enable").state == "off"
    await c.async_refresh()
    await c.async_refresh()
    assert c.engine.manual is None and not c.release().control


async def test_changed_mapping_voids_release(ha):
    entry = await ha.setup_product()
    await ha.commission()
    assert entry.runtime_data.release().control
    flow = await ha.hass.config_entries.options.async_init(entry.entry_id)
    flow = await ha.hass.config_entries.options.async_configure(
        flow["flow_id"], {"next_step_id": "charger"})
    await ha.hass.config_entries.options.async_configure(flow["flow_id"], {
        "charger_enable": "input_boolean.contactor",
        "charger_current": "input_number.current",
        "charger_state": "input_select.state", "charger_power": "sensor.wallbox"})
    await ha.hass.async_block_till_done()
    release = entry.runtime_data.release()
    assert not release.control and release.control_reason == "device_changed"


async def mark_tested(ha, coordinator, *phases: int) -> None:
    """As if the contactor had been switched and verified in manual operation."""
    for count in phases:
        coordinator.engine.phase_tested = count
        coordinator._record_phase_test()
    coordinator.engine.phase_tested = None


async def test_phase_switching_is_tested_then_activated(ha):
    entry = await ha.setup_product()
    with pytest.raises(ServiceValidationError):  # no contactor
        await ha.call("activate_phase_switching")

    async def contactor(feedback: str, **interlock: str) -> None:
        options = ha.hass.config_entries.options
        flow = await options.async_init(entry.entry_id)
        flow = await options.async_configure(
            flow["flow_id"], {"next_step_id": "contactor"})
        await options.async_configure(flow["flow_id"], {
            "contactor_switch": "input_boolean.contactor",
            "contactor_feedback": feedback, **interlock})
        await ha.hass.async_block_till_done()

    await contactor("input_boolean.contactor")
    await mark_tested(ha, entry.runtime_data, 1, 3)
    with pytest.raises(ServiceValidationError):  # feedback is not independent
        await ha.call("activate_phase_switching")
    await contactor("input_boolean.feedback",
                    contactor_interlock="input_boolean.interlock")
    assert entry.runtime_data.phase_tested() == []  # another contactor
    await mark_tested(ha, entry.runtime_data, 3)
    with pytest.raises(ServiceValidationError):  # only one position
        await ha.call("activate_phase_switching")
    await mark_tested(ha, entry.runtime_data, 1)
    assert not entry.runtime_data.release().phase  # never on its own
    await ha.call("activate_phase_switching")
    assert entry.runtime_data.release().phase
    # switched off by hand it can be activated again, the test still counts
    await ha.call("revoke_commissioning", scope="phase")
    assert not entry.runtime_data.release().phase
    await ha.call("activate_phase_switching")
    await ha.hass.config_entries.async_reload(entry.entry_id)
    assert entry.runtime_data.release().phase
    # a changed mapping needs a new test
    await contactor("input_boolean.feedback")
    assert entry.runtime_data.release().phase_reason == "phase_hardware_changed"
    with pytest.raises(ServiceValidationError):
        await ha.call("activate_phase_switching")
    # manual operation may switch, that is the test
    await ha.call("start_manual")
    assert entry.runtime_data.release().phase


async def test_documented_acceptance_of_older_versions_stays_valid(ha):
    entry = await ha.setup_product()
    c = entry.runtime_data
    c.entities.update(contactor_switch="input_boolean.contactor",
                      contactor_feedback="input_boolean.feedback")
    c.commissioning["phase"] = {
        "person": "x", "reference": "y", "fingerprint": c.phase_fingerprint()}
    assert c.release().phase


async def test_own_entities_are_no_inputs(ha):
    entry = await ha.setup_product()
    c = entry.runtime_data
    own = next(
        e.entity_id for e in er.async_entries_for_config_entry(
            er.async_get(ha.hass), entry.entry_id)
        if e.unique_id.endswith("vehicle_connected"))
    options = ha.hass.config_entries.options
    flow = await options.async_init(entry.entry_id)
    form = await options.async_configure(flow["flow_id"], {"next_step_id": "charger"})
    good = {
        "charger_enable": "input_boolean.enable",
        "charger_current": "input_number.current",
        "charger_state": "input_select.state", "charger_power": "sensor.wallbox"}
    with pytest.raises(vol.Invalid):  # not offered and not accepted
        form["data_schema"]({**good, "vehicle_connected": own})
    form["data_schema"]({**good, "vehicle_connected": "input_boolean.feedback"})
    options.async_abort(flow["flow_id"])
    # a mapping saved by an older version is ignored: unplugging ends the session
    data = entry.data
    ha.hass.config_entries.async_update_entry(entry, data={
        **data, "entities": {**data["entities"], "vehicle_connected": own}})
    await ha.hass.async_block_till_done()
    c = entry.runtime_data
    assert "vehicle_connected" not in c.entities
    c.engine.continuous_once = True
    await c.async_refresh()
    assert c.data["session"] is not None
    await ha.hass.services.async_call("input_select", "select_option", {
        "entity_id": "input_select.state", "option": "charger_free"}, blocking=True)
    await c.async_refresh()
    assert c.data["session"] is None and not c.engine.continuous_once
    # the dialog does not suggest it either
    flow = await options.async_init(entry.entry_id)
    form = await options.async_configure(flow["flow_id"], {"next_step_id": "charger"})
    suggested = {k.schema: (k.description or {}).get("suggested_value")
                 for k in form["data_schema"].schema}
    assert suggested["vehicle_connected"] is None
    assert suggested["charger_enable"] == "input_boolean.enable"


async def charging(ha) -> None:
    await ha.commission()
    await ha.call("set_mode", mode="fast")
    for entry in ha.hass.config_entries.async_entries("ha_smart_charging"):
        await entry.runtime_data.async_refresh()
    assert ha.hass.states.get("input_boolean.enable").state == "on"
    await ha.hass.services.async_call("input_select", "select_option", {
        "entity_id": "input_select.state", "option": "charger_charging"}, blocking=True)


async def test_reload_does_not_interrupt_charging(ha):
    entry = await ha.setup_product()
    await charging(ha)
    calls = device_calls(ha.hass)
    old = entry.runtime_data
    await ha.hass.config_entries.async_reload(entry.entry_id)
    await entry.runtime_data.async_refresh()
    assert ha.hass.states.get("input_boolean.enable").state == "on" and not calls
    # the old one is silent, even if something still refreshes it
    old.engine.set_mode("off")
    await old.async_refresh()
    await old._async_update_data()
    assert not calls


@pytest.mark.parametrize("how", ["disable", "remove"])
async def test_charging_stops_when_nobody_controls_it_any_more(ha, how):
    entry = await ha.setup_product()
    await charging(ha)
    entries = ha.hass.config_entries
    if how == "disable":
        await entries.async_set_disabled_by(
            entry.entry_id, ConfigEntryDisabler.USER)
    else:
        await entries.async_remove(entry.entry_id)
    assert ha.hass.states.get("input_boolean.enable").state == "off"


async def test_reload_waits_for_a_phase_change(ha, monkeypatch):
    monkeypatch.setattr(coordinator_module, "CLOSE_POLL", 0.1)
    entry = await ha.setup_product()
    options = ha.hass.config_entries.options
    flow = await options.async_init(entry.entry_id)
    flow = await options.async_configure(flow["flow_id"], {"next_step_id": "contactor"})
    await options.async_configure(flow["flow_id"], {
        "contactor_switch": "input_boolean.contactor",
        "contactor_feedback": "input_boolean.feedback"})
    await ha.hass.async_block_till_done()
    await ha.commission()
    await mark_tested(ha, entry.runtime_data, 1, 3)
    await ha.call("activate_phase_switching")
    c = entry.runtime_data
    c.engine.settings.update({"phase_settle_s": 10, "phase_mode": "3"})
    for _ in range(6):
        await c.async_refresh()
    assert c.engine.fsm.switching
    assert ha.hass.states.get("input_boolean.contactor").state == "on"
    reload = ha.hass.async_create_task(
        ha.hass.config_entries.async_reload(entry.entry_id))
    await asyncio.sleep(0.5)
    assert not reload.done()
    await ha.hass.services.async_call(
        "input_boolean", "turn_on", {"entity_id": "input_boolean.feedback"},
        blocking=True)
    await asyncio.wait_for(reload, 30)
    fsm = entry.runtime_data.engine.fsm
    assert entry.runtime_data is not c and fsm.fault is None and fsm.position == 3


async def test_button_of_older_versions_is_removed(ha):
    entry = await ha.setup_product()
    registry = er.async_get(ha.hass)
    old = registry.async_get_or_create(
        "button", "ha_smart_charging", "old", config_entry=entry)
    await ha.hass.config_entries.async_reload(entry.entry_id)
    assert registry.async_get(old.entity_id) is None


async def test_voltages_replace_the_auxiliary_contact(ha):
    entry = await ha.setup_product()
    options = ha.hass.config_entries.options

    async def save(step: str, data: dict) -> None:
        flow = await options.async_init(entry.entry_id)
        flow = await options.async_configure(flow["flow_id"], {"next_step_id": step})
        await options.async_configure(flow["flow_id"], data)
        await ha.hass.async_block_till_done()

    async def activate() -> None:
        await mark_tested(ha, entry.runtime_data, 1, 3)
        await ha.call("activate_phase_switching")

    await save("contactor", {"contactor_switch": "input_boolean.contactor"})
    with pytest.raises(ServiceValidationError):  # no feedback at all
        await activate()
    for phase, volts in (("l2", "231"), ("l3", "229")):
        ha.hass.states.async_set(f"sensor.{phase}", volts, {"unit_of_measurement": "V"})
    charger = {
        "charger_enable": "input_boolean.enable",
        "charger_current": "input_number.current",
        "charger_state": "input_select.state", "charger_power": "sensor.wallbox"}
    await save("charger", {
        **charger, "voltage_l2": "sensor.l2", "voltage_l3": "sensor.l2"})
    with pytest.raises(ServiceValidationError):  # the same sensor twice
        await activate()
    await save("charger", {
        **charger, "voltage_l2": "sensor.l2", "voltage_l3": "sensor.l3"})
    await activate()
    data = entry.runtime_data.data
    assert entry.runtime_data.release().phase
    assert data["adapter"]["phase_feedback"] == "voltage"
    assert data["measured"]["contactor_feedback"]["value"] is True
    # an auxiliary contact takes over and needs a new test
    await save("contactor", {
        "contactor_switch": "input_boolean.contactor",
        "contactor_feedback": "input_boolean.feedback"})
    assert not entry.runtime_data.release().phase
    assert entry.runtime_data.data["measured"]["contactor_feedback"]["value"] is False


async def test_open_card_follows_a_reload(ha):
    entry = await ha.setup_product()
    sent = []
    connection = SimpleNamespace(
        subscriptions={}, user=SimpleNamespace(is_admin=True),
        send_message=lambda message: sent.append(message["event"]),
        send_result=lambda _id: None)
    ws_subscribe(ha.hass, connection, {"id": 1})
    old = entry.runtime_data
    flow = await ha.hass.config_entries.options.async_init(entry.entry_id)
    flow = await ha.hass.config_entries.options.async_configure(
        flow["flow_id"], {"next_step_id": "contactor"})
    await ha.hass.config_entries.options.async_configure(
        flow["flow_id"], {"contactor_switch": "input_boolean.contactor"})
    await ha.hass.async_block_till_done()
    assert entry.runtime_data is not old
    assert not all(view["available"] for view in sent)  # while unloaded
    assert sent[-1]["available"]
    assert sent[-1]["adapter"]["entities"]["contactor_switch"]
    count = len(sent)
    await entry.runtime_data.async_refresh()
    assert len(sent) == count + 1
    connection.subscriptions[1]()
    await entry.runtime_data.async_refresh()
    assert len(sent) == count + 1


async def test_sink_has_its_own_gate(ha):
    entry = await ha.setup_product()
    calls = device_calls(ha.hass)
    record = CommandRecord(1, None, "x", None, "t", "fast", CommandType.ENABLE, None,
                           None, 1, "x")
    result = await entry.runtime_data.sink.send(record)
    assert not result.ok and result.error == "not_released" and not calls


async def test_split_grid_sensors(ha):
    ha.power("imp", 0)
    ha.power("exp", 5000)
    entry = await ha.setup_product(grid_import="sensor.imp", grid_export="sensor.exp")
    assert entry.runtime_data.data["measured"]["grid_w"]["value"] == -5000


async def test_vehicles_plans_guest_and_restart(ha, folder):
    entry = await ha.setup_product()
    await ha.call("save_vehicle", name="Auto", capacity_kwh=60,
                  soc_entity="input_number.soc")
    await ha.call("save_vehicle", name="Zweitwagen")
    first, second = (v["id"] for v in entry.runtime_data.data["vehicles"])
    await ha.call("save_plan", vehicle_id=first, time="07:00", target_soc=80,
                  weekdays=[0, 1, 2, 3, 4, 5, 6])
    await ha.call("update_settings", settings={"pv_share_pct": 75})
    await ha.call("set_mode", mode="smart")
    view = entry.runtime_data.data
    assert view["soc"] == 50 and view["decision"]["plan"]["need_kwh"] == 20
    with pytest.raises(ServiceValidationError):
        await ha.call("update_settings", settings={"min_current_a": 3})
    await ha.call("select_vehicle", vehicle_id=second)
    assert entry.runtime_data.data["decision"]["plan"] is None
    await ha.call("start_guest", target_kwh=5)
    assert entry.runtime_data.data["soc"] is None
    await ha.hass.async_stop(force=True)

    again = await boot(folder)
    try:
        data = again.hass.config_entries.async_entries(
            "ha_smart_charging")[0].runtime_data.data
        assert [v["name"] for v in data["vehicles"]] == ["Auto", "Zweitwagen"]
        assert data["plans"][0]["target_soc"] == 80
        assert data["settings"]["pv_share_pct"] == 75
        assert data["guest"]["target_kwh"] == 5 and data["mode"] == "smart"
    finally:
        await again.hass.async_stop(force=True)


async def test_forecast_solar_service_feeds_the_plan(ha):
    """Response shape as in the Home Assistant 2026.12 service."""
    entry = await ha.setup_product()
    start = dt_util.now().replace(minute=0, second=0, microsecond=0)
    seen = []

    async def forecast(call):
        seen.append(dict(call.data))
        hours = {(start + timedelta(hours=h)).isoformat(): 6000 for h in range(24)}
        return {"watts": {}, "wh_period": hours}

    ha.hass.services.async_register(
        "forecast_solar", "get_forecast", forecast,
        supports_response=SupportsResponse.ONLY)
    ha.hass.config_entries.async_update_entry(entry, data={
        **entry.data, "forecast": {"forecast_solar": ["plant", "plant"]}})
    await ha.hass.async_block_till_done()
    data = entry.runtime_data.data
    assert len(seen) == 1 and seen[0]["config_entry"] == "plant"
    assert data["forecast"]["pv_problem"] is None
    # 6000 W minus 20 % margin minus 300 W base load
    assert data["forecast"]["slots"][0]["surplus_w"] == pytest.approx(4500)


async def test_card_url_follows_the_content(tmp_path):
    """Browsers must not mix an old module with a new card."""
    (tmp_path / "a.js").write_text("1")
    first = frontend_hash(tmp_path)
    assert first == frontend_hash(tmp_path)
    (tmp_path / "a.js").write_text("2")
    assert first != frontend_hash(tmp_path)


async def test_unavailable_wallbox(ha):
    entry = await ha.setup_product()
    await ha.commission()
    ha.hass.states.async_set("input_boolean.enable", "unavailable")
    calls = device_calls(ha.hass)
    await ha.call("set_mode", mode="fast")
    data = entry.runtime_data.data
    assert data["decision"]["reason"] == "charger_unavailable" and not calls


async def test_topac_detection_by_role(ha):
    """Entities named arbitrarily are found by the roles of the Shelly integration."""
    hass = ha.hass
    host = await ha.setup_product()
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=host.entry_id, identifiers={("shelly", "AABBCC")},
        model="TopAC", sw_version="1.0")
    registry = er.async_get(hass)
    units = {"charger_power": "kW"}
    values = {"charger_enable": "off", "charger_current": "6",
              "charger_state": "charger_insert", "charger_power": "1.5"}
    for index, (key, (domain, suffix)) in enumerate(shelly_topac.ROLES.items()):
        item = registry.async_get_or_create(
            domain, "shelly", f"AABBCC-comp:{200 + index}-{suffix}",
            suggested_object_id=f"xyz_{index}", device_id=device.id,
            config_entry=host)
        hass.states.async_set(item.entity_id, values.get(key, "0"),
                              {"unit_of_measurement": units.get(key, "kWh")})
    found = shelly_topac.detect(hass, device.id)
    assert set(found) == set(shelly_topac.ROLES)
    assert shelly_topac.verify(hass, found) == []
    assert "not_topac:charger_enable" in shelly_topac.verify(
        hass, {**found, "charger_enable": "input_boolean.enable"})
    result = await ha.flow(
        "ha_smart_charging",
        {"name": "TopAC", "adapter": "shelly_topac", "device_id": device.id},
        found, {"grid_power": "sensor.grid"}, {})
    await hass.async_block_till_done()
    c = result["result"].runtime_data
    assert c.data["measured"]["power_w"]["value"] == 1500
    assert c.data["measured"]["charger_state"]["value"] == "connected"
    c.commissioning["control"] = {"fingerprint": c.fingerprint()}
    c.control_active = True
    assert c.release().control
    dr.async_get(hass).async_update_device(device.id, sw_version="2.0")
    assert c.release().control_reason == "device_changed"


def test_v1_migration_keeps_everything():
    old = {
        "vehicles": {"a": {"name": "Auto", "battery_kwh": 58, "soc_sensor": "sensor.s",
                           "efficiency": 90, "plans": [
                               {"departure": "07:00:00", "target": 80,
                                "weekdays": [0]}]}},
        "settings": {"pv_share_pct": 50, "min_current_a": 2, "unknown": 1},
    }
    new = migrate_v1(old)
    engine = new["engine"]
    assert engine["vehicles"][0]["capacity_kwh"] == 58
    assert engine["vehicles"][0]["efficiency"] == 0.9
    assert engine["plans"][0]["time"] == "07:00"
    assert engine["plans"][0]["vehicle_id"] == "a"
    assert engine["settings"]["pv_share_pct"] == 50
    assert engine["settings"]["min_current_a"] == 6
    assert new["legacy_v1"] == old and new["control_active"] is False


def test_every_reason_is_known_everywhere():
    """A reason missing in the enum sensor would stop the sensor from updating."""
    from custom_components.ha_smart_charging.sensor import REASONS

    root = pathlib.Path("custom_components/ha_smart_charging")
    code = "".join((root / "core" / f"{n}.py").read_text("utf-8")
                   for n in ("controller", "engine"))
    used = set(re.findall(r'(?:halt|stop)\(\s*"(\w+)"', code))
    for line in re.findall(r"d(?:ecision)?\.reason(?:, d\.limit)? = (.+)", code):
        used |= set(re.findall(r'"(\w+)"', line)) - {
            "vehicle", "user", "pv", "data", "plan", "grid", "phase"}
    assert {"continuous", "pv_short", "phase_switching", "plan_grid_max",
            "min_soc"} <= used
    assert used <= set(REASONS)
    card = (root / "frontend" / "hasc-i18n.js").read_text("utf-8")
    keys = re.findall(r'(?:^|, ) *(\w+): \[+"', card, re.M)
    assert len(keys) > 300
    assert not {k for k in keys if keys.count(k) > 1}  # the last one would win
    for reason in REASONS:
        assert f" r_{reason}: [" in card, reason
    for lang in ("de", "en"):
        text = json.loads((root / "translations" / f"{lang}.json").read_text("utf-8"))
        assert set(text["entity"]["sensor"]["status"]["state"]) == set(REASONS)


async def test_limit_and_continuous_entities(ha):
    await ha.setup_product()
    await ha.call("save_vehicle", name="Auto")
    await ha.call("set_mode", mode="smart")
    states = ha.hass.states
    select = next(s for s in states.async_all("select")
                  if "once" in s.attributes["options"])
    assert select.state == "off"
    call = ha.hass.services.async_call
    await call("select", "select_option",
               {"entity_id": select.entity_id, "option": "once"}, blocking=True)
    await call("ha_smart_charging", "set_limit", {"limit_soc": 70}, blocking=True)
    await ha.hass.async_block_till_done()
    assert states.get(select.entity_id).state == "once"
    assert "continuous" in {s.state for s in states.async_all("sensor")}
    assert "70" in {s.state.removesuffix(".0") for s in states.async_all("number")}
