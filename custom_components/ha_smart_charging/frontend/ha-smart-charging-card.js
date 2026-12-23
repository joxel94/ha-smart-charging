import { HascBase } from "./hasc-base.js";

class HaSmartChargingCard extends HascBase {
  static getStubConfig() { return {}; }
  static getConfigForm() {
    return { schema: [{ name: "entry_id", selector: { config_entry: { integration: "ha_smart_charging" } } }] };
  }
}
// right after an update a cached start page may already have loaded the previous version
if (!customElements.get("ha-smart-charging-card")) {
  customElements.define("ha-smart-charging-card", HaSmartChargingCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "ha-smart-charging-card", name: "HA Smart Charging",
    description: "PV-Überschussladen, Ladepläne und Befehlsübersicht",
  });
}
