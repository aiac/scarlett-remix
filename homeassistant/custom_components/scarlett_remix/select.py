"""Selects: volume control (knob / software) and preset."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity

from .const import DOMAIN
from .entity import ScarlettEntity

NO_PRESET = "—"


async def async_setup_entry(hass, entry, async_add_entities):
    hub = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([VolumeControl(hub), Preset(hub), SpeakerSet(hub)])


class VolumeControl(ScarlettEntity, SelectEntity):
    _attr_options = ["Knob", "Software"]

    def __init__(self, hub):
        super().__init__(hub, "volume_control", "Volume control", "mdi:knob")

    @property
    def current_option(self):
        return "Knob" if self.mon.get("hw_control", True) else "Software"

    async def async_select_option(self, option: str) -> None:
        await self.hub.async_monitor("hw_control", option == "Knob")


class Preset(ScarlettEntity, SelectEntity):
    def __init__(self, hub):
        super().__init__(hub, "preset", "Preset", "mdi:playlist-music")

    @property
    def options(self) -> list[str]:
        return [NO_PRESET] + sorted(self.cfg.get("presets", {}).keys())

    @property
    def current_option(self):
        name = self.cfg.get("preset", {}).get("name")
        return name if name in self.cfg.get("presets", {}) else NO_PRESET

    async def async_select_option(self, option: str) -> None:
        if option != NO_PRESET:
            await self.hub.async_cmd(op="preset_load", name=option)


class SpeakerSet(ScarlettEntity, SelectEntity):
    def __init__(self, hub):
        super().__init__(hub, "speaker_set", "Speakers", "mdi:speaker-multiple")

    @property
    def options(self) -> list[str]:
        return [st["name"] for st in self.mon.get("speaker_sets", [])] or ["Main"]

    @property
    def current_option(self):
        opts = self.options
        return opts[min(self.mon.get("speaker_set", 0), len(opts) - 1)]

    async def async_select_option(self, option: str) -> None:
        if not self.mon.get("speaker_switching"):
            await self.hub.async_monitor("speaker_switching", True)
        await self.hub.async_monitor("speaker_set", self.options.index(option))
