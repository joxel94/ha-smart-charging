"""Constants of the productive integration."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.const import Platform

DOMAIN = "ha_smart_charging"
VERSION = "2.6.0"
UPDATE_INTERVAL = timedelta(seconds=10)
FORECAST_INTERVAL = timedelta(minutes=5)
FORECAST_RETRY = timedelta(seconds=30)
# sent with the new coordinator after loading and with None after unloading
SIGNAL_LOADED = "ha_smart_charging_loaded_{}"
FRONTEND_URL = "/ha_smart_charging_static"
CARD_FILE = "ha-smart-charging-card.js"

CONF_ADAPTER = "adapter"
CONF_DEVICE = "device_id"
CONF_ENTITIES = "entities"
CONF_FORECAST = "forecast"

ADAPTER_TOPAC = "shelly_topac"
ADAPTER_GENERIC = "generic"

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]
