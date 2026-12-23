"""Makes the Lovelace card known to the browser.

The card is a dashboard resource: browsers ask for that list on every start, while the
start page with its extra modules may come from a cache and name a file of an old version.
"""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.components.lovelace.resources import ResourceStorageCollection
from homeassistant.core import HomeAssistant
from homeassistant.util.hass_dict import HassKey

from .const import CARD_FILE, DOMAIN, FRONTEND_URL

FRONTEND = Path(__file__).parent / "frontend"
CARD_URL: HassKey[str] = HassKey(f"{DOMAIN}_card_url")


def frontend_hash(folder: Path) -> str:
    """Changes with the content of any card file.

    It is part of the path, so relative imports of the card get it as well and no
    browser keeps an old module next to a new one.
    """
    digest = sha256()
    for file in sorted(folder.glob("*.js")):
        digest.update(file.read_bytes())
    return digest.hexdigest()[:12]


def _resources(hass: HomeAssistant) -> ResourceStorageCollection | None:
    """The editable resource list, None if the user keeps it in YAML."""
    data = hass.data.get(LOVELACE_DATA)
    resources = data.resources if data else None
    return resources if isinstance(resources, ResourceStorageCollection) else None


def _own(resources: ResourceStorageCollection) -> list[dict]:
    items = resources.async_items()
    return [r for r in items if r["url"].startswith(f"{FRONTEND_URL}/")]


async def async_serve_card(hass: HomeAssistant) -> None:
    """Serve the files once; the content never changes under the same address."""
    version = await hass.async_add_executor_job(frontend_hash, FRONTEND)
    folder = f"{FRONTEND_URL}/{version}"
    await hass.http.async_register_static_paths(
        [StaticPathConfig(folder, str(FRONTEND), cache_headers=True)])
    hass.data[CARD_URL] = f"{folder}/{CARD_FILE}"
    if _resources(hass) is None:
        add_extra_js_url(hass, hass.data[CARD_URL])


async def async_add_resource(hass: HomeAssistant) -> None:
    """Exactly one resource with the address of this version."""
    if (resources := _resources(hass)) is None:
        return
    await resources.async_get_info()  # loads the list
    url, own = hass.data[CARD_URL], _own(resources)
    if not own:
        await resources.async_create_item({"res_type": "module", "url": url})
    elif own[0]["url"] != url:
        await resources.async_update_item(own[0]["id"], {"url": url})
    for extra in own[1:]:
        await resources.async_delete_item(extra["id"])


async def async_remove_resource(hass: HomeAssistant) -> None:
    if (resources := _resources(hass)) is None:
        return
    await resources.async_get_info()
    for item in _own(resources):
        await resources.async_delete_item(item["id"])
