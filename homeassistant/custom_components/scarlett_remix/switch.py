"""Switches: monitor section (hardware Dim/Mute/L/R), mono, talkback, speakers, mixes, outputs, detection."""
from __future__ import annotations

from typing import Any, Callable

from homeassistant.components.switch import SwitchEntity
from homeassistant.helpers.entity import EntityCategory

from .const import DOMAIN
from .entity import ScarlettEntity, out_pairs

MONITOR = [("mute", "Mute", "mdi:volume-off"), ("dim", "Dim", "mdi:volume-low"),
           ("l_mute", "Left mute", "mdi:speaker"), ("r_mute", "Right mute", "mdi:speaker"),
           ("mono", "Mono", "mdi:circle-outline"),
           ("speaker_switching", "Speaker switching", "mdi:swap-horizontal")]


async def async_setup_entry(hass, entry, async_add_entities):
    hub = hass.data[DOMAIN][entry.entry_id]
    ents: list[SwitchEntity] = []
    for f, name, icon in MONITOR:
        ents.append(FnSwitch(hub, f"sw_{f}", name, icon,
                             lambda h, f=f: h.config["monitor"][f],
                             lambda h, v, f=f: h.async_monitor(f, v),
                             EntityCategory.CONFIG if f == "speaker_switching" else None))
    ents.append(FnSwitch(hub, "sw_talkback", "Talkback", "mdi:microphone-message",
                         lambda h: h.config["talkback"]["on"],
                         lambda h, v: h.async_cmd(op="talkback", field="on", value=v)))
    ents.append(FnSwitch(hub, "sw_watcher", "Audio detection", "mdi:ear-hearing",
                         lambda h: h.config.get("watcher", {}).get("enabled", True),
                         lambda h, v: h.async_cmd(op="watcher", field="enabled", value=v), EntityCategory.CONFIG))
    for k in range(len(hub.config.get("mixes", []))):
        ents.append(FnSwitch(hub, f"sw_mix{k}_mute", f"{hub.config['mixes'][k]['name']} mute", "mdi:volume-mute",
                             lambda h, k=k: h.config["mixes"][k]["mute"],
                             lambda h, v, k=k: h.async_cmd(op="mix", mix=k, field="mute", value=v)))
    for p, name in enumerate(out_pairs(hub)):
        async def set_out(h, v, p=p):
            for b in (2 * p, 2 * p + 1):
                await h.async_cmd(op="monitor", field="out_mute", bus=b, value=v)
        ents.append(FnSwitch(hub, f"sw_out{p}_mute", f"{name} mute", "mdi:volume-mute",
                             lambda h, p=p: h.config["monitor"]["out_mute"][2 * p] and h.config["monitor"]["out_mute"][2 * p + 1],
                             set_out))
    async_add_entities(ents)


class FnSwitch(ScarlettEntity, SwitchEntity):
    def __init__(self, hub, key, name, icon, getter: Callable, setter: Callable, category=None):
        super().__init__(hub, key, name, icon)
        self._get, self._set = getter, setter
        if category:
            self._attr_entity_category = category

    @property
    def is_on(self) -> bool | None:
        try:
            return bool(self._get(self.hub))
        except (KeyError, IndexError):
            return None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(self.hub, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(self.hub, False)
