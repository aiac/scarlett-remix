"""Scarlett ReMix (Focusrite Scarlett 18i20 1st Gen) integration — local push over HTTP/SSE."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady

from .const import DOMAIN, PLATFORMS
from .hub import ScarlettHub


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    hub = ScarlettHub(hass, entry.data[CONF_HOST], entry.data[CONF_PORT], entry.data.get(CONF_PASSWORD, ""))
    try:
        await hub.async_start()
    except Exception as err:  # noqa: BLE001
        raise ConfigEntryNotReady(f"Cannot reach Scarlett ReMix: {err}") from err
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = hub
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        hub: ScarlettHub = hass.data[DOMAIN].pop(entry.entry_id)
        await hub.async_stop()
    return ok
