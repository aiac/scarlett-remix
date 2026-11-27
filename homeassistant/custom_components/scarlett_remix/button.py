"""Buttons: SoundWatcher-style manual ON / OFF, save to device."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.helpers.entity import EntityCategory

from .const import DOMAIN
from .entity import ScarlettEntity


async def async_setup_entry(hass, entry, async_add_entities):
    hub = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([
        Fn(hub, "watcher_on", "Turn ON", {"op": "watcher_on"}, "mdi:power-plug"),
        Fn(hub, "watcher_off", "Turn OFF", {"op": "watcher_off"}, "mdi:power-plug-off"),
        Fn(hub, "save_to_device", "Save to device", {"op": "save_to_hardware"}, "mdi:content-save", EntityCategory.CONFIG),
    ] + [
        Fn(hub, f"target{i}_{kind}", f"{t['name']} {kind.upper()}", {"op": f"watcher_{kind}", "target": i},
           "mdi:power-plug" if kind == "on" else "mdi:power-plug-off")
        for i, t in enumerate(hub.config.get("watcher", {}).get("targets", [])) for kind in ("on", "off")
    ])


class Fn(ScarlettEntity, ButtonEntity):
    def __init__(self, hub, key, name, payload, icon=None, category=None):
        super().__init__(hub, key, name, icon)
        self._payload = payload
        if category:
            self._attr_entity_category = category

    async def async_press(self) -> None:
        await self.hub.async_cmd(**self._payload)
