"""Numbers: monitor level (software) and mix masters."""
from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode

from .const import DOMAIN
from .entity import ScarlettEntity


async def async_setup_entry(hass, entry, async_add_entities):
    hub = hass.data[DOMAIN][entry.entry_id]
    ents = [MonitorLevel(hub)]
    for k in range(len(hub.config.get("mixes", []))):
        ents.append(MixMaster(hub, k))
    async_add_entities(ents)


class MonitorLevel(ScarlettEntity, NumberEntity):
    _attr_native_min_value = -80
    _attr_native_max_value = 0
    _attr_native_step = 0.5
    _attr_native_unit_of_measurement = "dB"
    _attr_mode = NumberMode.SLIDER

    def __init__(self, hub):
        super().__init__(hub, "monitor_level", "Monitor level", "mdi:volume-high")

    @property
    def native_value(self):
        return max(-80.0, self.mon.get("level", -80.0))

    async def async_set_native_value(self, value: float) -> None:
        await self.hub.async_set_level(value)      # switches the monitor to software control


class MixMaster(ScarlettEntity, NumberEntity):
    _attr_native_min_value = -60
    _attr_native_max_value = 6
    _attr_native_step = 0.5
    _attr_native_unit_of_measurement = "dB"
    _attr_mode = NumberMode.SLIDER

    def __init__(self, hub, k):
        super().__init__(hub, f"mix{k}_master", f"{hub.config['mixes'][k]['name']} master", "mdi:tune-vertical")
        self.k = k

    @property
    def native_value(self):
        return max(-60.0, self.cfg["mixes"][self.k]["master"])

    async def async_set_native_value(self, value: float) -> None:
        await self.hub.async_cmd(op="mix", mix=self.k, field="master", value=value)
