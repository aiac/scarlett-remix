"""Binary sensors: audio detection (SoundWatcher-style), interface connection, clock sync."""
from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.helpers.entity import EntityCategory

from .const import DOMAIN
from .entity import ScarlettEntity


async def async_setup_entry(hass, entry, async_add_entities):
    hub = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([
        Fn(hub, "audio_on", "Audio", lambda h: h.watcher.get("on"), BinarySensorDeviceClass.SOUND, "mdi:speaker"),
        Fn(hub, "audio_signal", "Audio signal", lambda h: h.watcher.get("playing"), BinarySensorDeviceClass.SOUND,
           category=EntityCategory.DIAGNOSTIC),
        Fn(hub, "connected", "Interface connected", lambda h: h.info.get("connected"), BinarySensorDeviceClass.CONNECTIVITY,
           category=EntityCategory.DIAGNOSTIC),
        Fn(hub, "clock_sync", "Clock locked", lambda h: h.info.get("sync"), None, "mdi:sine-wave", EntityCategory.DIAGNOSTIC),
    ])


class Fn(ScarlettEntity, BinarySensorEntity):
    def __init__(self, hub, key, name, getter, device_class=None, icon=None, category=None):
        super().__init__(hub, key, name, icon)
        self._get = getter
        self._attr_device_class = device_class
        if category:
            self._attr_entity_category = category

    @property
    def is_on(self):
        v = self._get(self.hub)
        return None if v is None else bool(v)
