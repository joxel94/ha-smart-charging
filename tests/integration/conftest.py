"""Boots the real Home Assistant core with both integrations."""

from __future__ import annotations

import asyncio
import os
import shutil
from pathlib import Path

import pytest_asyncio
from homeassistant import bootstrap
from homeassistant.runner import RuntimeConfig

ROOT = Path(__file__).parents[2]
CONFIG = """
homeassistant:
  name: Test
  latitude: 50
  longitude: 10
  elevation: 100
  unit_system: metric
  time_zone: Europe/Berlin
http:
  server_host: 127.0.0.1
  server_port: {port}
websocket_api:
frontend:
input_boolean:
  enable: {{}}
  contactor: {{}}
  feedback: {{}}
  interlock: {{}}
input_number:
  current: {{min: 6, max: 16, step: 1, initial: 6}}
  soc: {{min: 0, max: 100, initial: 50}}
input_select:
  state:
    options: [charger_free, charger_insert, charger_charging, charger_fault]
    initial: charger_insert
"""


class Ha:
    def __init__(self, hass) -> None:
        self.hass = hass
        self.power("grid", 300)
        self.power("wallbox", 0)
        self.power("pv", 0)

    def power(self, name: str, watts: float) -> None:
        self.hass.states.async_set(
            f"sensor.{name}", str(watts), {"unit_of_measurement": "W"}, True)

    async def flow(self, domain: str, *steps: dict):
        flows = self.hass.config_entries.flow
        result = await flows.async_init(domain, context={"source": "user"})
        for data in steps:
            assert result["type"] == "form", result
            result = await flows.async_configure(result["flow_id"], data)
        return result

    async def setup_product(self, **grid):
        result = await self.flow(
            "ha_smart_charging", {"name": "Garage", "adapter": "generic"},
            {"charger_enable": "input_boolean.enable",
             "charger_current": "input_number.current",
             "charger_state": "input_select.state", "charger_power": "sensor.wallbox"},
            grid or {"grid_power": "sensor.grid", "pv_power": ["sensor.pv"]}, {})
        assert result["type"] == "create_entry", result
        await self.hass.async_block_till_done()
        return result["result"]

    async def call(self, service: str, domain: str = "ha_smart_charging", **data) -> None:
        await self.hass.services.async_call(domain, service, data, blocking=True)
        await self.hass.async_block_till_done()

    async def commission(self) -> None:
        await self.call(
            "confirm_control_commissioning", person="Tester", reference="Mock 1",
            date="2026-12-22", limits_checked=True, stop_checked=True,
            readback_checked=True)
        await self.call("set_control", active=True)


async def boot(folder: Path):
    hass = await bootstrap.async_setup_hass(RuntimeConfig(
        config_dir=str(folder), skip_pip=True, verbose=False, log_no_color=True))
    # the detection stays active, but may be enabled only once per process
    bootstrap.block_async_io.enable = lambda: None
    assert hass is not None and not hass.config.recovery_mode
    await hass.async_start()
    await asyncio.wait_for(hass.async_block_till_done(), 30)
    return Ha(hass)


@pytest_asyncio.fixture
async def folder(tmp_path, unused_tcp_port):
    os.symlink(ROOT / "custom_components", tmp_path / "custom_components")
    (tmp_path / "configuration.yaml").write_text(CONFIG.format(port=unused_tcp_port))
    yield tmp_path
    shutil.rmtree(tmp_path, ignore_errors=True)


@pytest_asyncio.fixture
async def ha(folder):
    instance = await boot(folder)
    yield instance
    if instance.hass.state.name != "stopped":
        await instance.hass.async_stop(force=True)
