"""Base entity for Scarlett ReMix."""
from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .hub import ScarlettHub

def out_pairs(hub: ScarlettHub) -> list[str]:
    """Analogue output pairs of the connected model (older servers: the 18i20's five)."""
    pairs = getattr(hub, "model", {}).get("pairs")
    if not pairs:
        return ["Output 1-2", "Output 3-4", "Output 5-6", "Output 7-8", "Output 9-10"]
    return [p["name"] for p in pairs if p.get("kind") == "analogue"]


class ScarlettEntity(Entity):
    _attr_should_poll = False
    _attr_has_entity_name = True

    def __init__(self, hub: ScarlettHub, key: str, name: str, icon: str | None = None) -> None:
        self.hub = hub
        self._attr_unique_id = f"{hub.base}_{key}"
        self._attr_name = name
        if icon:
            self._attr_icon = icon
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, hub.base)},
            name=getattr(hub, "model", {}).get("name", "Scarlett 18i20"),
            manufacturer="Focusrite (Scarlett ReMix)",
            model=f'{getattr(hub, "model", {}).get("name", "Scarlett 18i20")} 1st Gen',
            configuration_url=hub.base,
        )

    @property
    def available(self) -> bool:
        return self.hub.online

    @property
    def cfg(self) -> dict:
        return self.hub.config

    @property
    def mon(self) -> dict:
        return self.hub.config.get("monitor", {})

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.hub.add_listener(self.async_write_ha_state))
