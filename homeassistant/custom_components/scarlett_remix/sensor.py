"""Sensors: sample rate, audio level, knob position (raw)."""
from __future__ import annotations

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.helpers.entity import EntityCategory

from .const import DOMAIN
from .entity import ScarlettEntity


async def async_setup_entry(hass, entry, async_add_entities):
    hub = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([
        Fn(hub, "sample_rate", "Sample rate", lambda h: h.info.get("sample_rate"), "Hz", "mdi:waveform", EntityCategory.DIAGNOSTIC),
        Fn(hub, "audio_level", "Audio level", lambda h: h.watcher.get("level"), "%", "mdi:equalizer", None, SensorStateClass.MEASUREMENT),
        Fn(hub, "monitor_level_state", "Monitor volume",
           lambda h: h.info.get("knob_db") if h.config.get("monitor", {}).get("hw_control") else h.config.get("monitor", {}).get("level"),
           "dB", "mdi:volume-high", None, SensorStateClass.MEASUREMENT),
    ])


class Fn(ScarlettEntity, SensorEntity):
    def __init__(self, hub, key, name, getter, unit=None, icon=None, category=None, state_class=None):
        super().__init__(hub, key, name, icon)
        self._get = getter
        self._attr_native_unit_of_measurement = unit
        if category:
            self._attr_entity_category = category
        if state_class:
            self._attr_state_class = state_class

    @property
    def native_value(self):
        return self._get(self.hub)
