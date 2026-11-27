"""Config flow: host, port and (optional) panel password of the Scarlett ReMix web server."""
from __future__ import annotations

from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import DEFAULT_PORT, DOMAIN


class ScarlettConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host, port = user_input[CONF_HOST].strip(), int(user_input[CONF_PORT])
            password = user_input.get(CONF_PASSWORD, "") or ""
            await self.async_set_unique_id(f"{host}:{port}")
            self._abort_if_unique_id_configured()
            headers = {"Authorization": f"Bearer {password}"} if password else {}
            try:
                session = async_get_clientsession(self.hass)
                async with session.get(f"http://{host}:{port}/api/state", headers=headers,
                                       timeout=aiohttp.ClientTimeout(total=8)) as r:
                    if r.status == 401:
                        errors["base"] = "invalid_auth"
                    else:
                        r.raise_for_status()
                        await r.json()
            except Exception:  # noqa: BLE001
                errors["base"] = "cannot_connect"
            if not errors:
                return self.async_create_entry(title=f"Scarlett ReMix ({host})",
                                               data={CONF_HOST: host, CONF_PORT: port, CONF_PASSWORD: password})
        schema = vol.Schema({vol.Required(CONF_HOST): str, vol.Required(CONF_PORT, default=DEFAULT_PORT): int,
                             vol.Optional(CONF_PASSWORD, default=""): str})
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)
