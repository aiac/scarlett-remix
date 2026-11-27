"""Connection to a Scarlett ReMix server: REST commands + Server-Sent Events push."""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Callable

import aiohttp

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

_LOGGER = logging.getLogger(__name__)


class ScarlettHub:
    def __init__(self, hass: HomeAssistant, host: str, port: int, password: str = "") -> None:
        self.hass = hass
        self.base = f"http://{host}:{port}"
        self.headers = {"Authorization": f"Bearer {password}"} if password else {}
        self.session = async_get_clientsession(hass)
        self.config: dict[str, Any] = {}
        self.info: dict[str, Any] = {}
        self.watcher: dict[str, Any] = {}
        self.model: dict[str, Any] = {}
        self.online = False
        self._listeners: set[Callable[[], None]] = set()
        self._task: asyncio.Task | None = None
        self._last_watch: tuple = ()

    # ------------------------------------------------------------ lifecycle
    async def async_fetch(self) -> None:
        async with self.session.get(f"{self.base}/api/state", headers=self.headers, timeout=aiohttp.ClientTimeout(total=10)) as r:
            r.raise_for_status()
            data = await r.json()
        self.config = data["config"]
        self.info = data["info"]
        self.watcher = data.get("watcher_rt", {})
        self.model = data.get("model", {})
        self.online = True

    async def async_start(self) -> None:
        await self.async_fetch()
        self._task = self.hass.loop.create_task(self._sse_loop())

    async def async_stop(self) -> None:
        if self._task:
            self._task.cancel()

    # ------------------------------------------------------------ push
    def add_listener(self, cb: Callable[[], None]) -> Callable[[], None]:
        self._listeners.add(cb)
        return lambda: self._listeners.discard(cb)

    def _notify(self) -> None:
        for cb in list(self._listeners):
            cb()

    async def _sse_loop(self) -> None:
        delay = 2
        while True:
            try:
                if not self.online:
                    await self.async_fetch()
                    self._notify()
                timeout = aiohttp.ClientTimeout(total=None, sock_read=60)
                async with self.session.get(f"{self.base}/api/events", headers=self.headers, timeout=timeout) as resp:
                    resp.raise_for_status()
                    delay = 2
                    event, data = None, []
                    async for raw in resp.content:
                        line = raw.decode("utf-8", "replace").rstrip("\r\n")
                        if line.startswith("event:"):
                            event = line[6:].strip()
                        elif line.startswith("data:"):
                            data.append(line[5:].strip())
                        elif line == "" and event:
                            self._handle(event, "\n".join(data))
                            event, data = None, []
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001
                if self.online:
                    _LOGGER.warning("Scarlett ReMix connection lost: %s", err)
                self.online = False
                self._notify()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)

    def _handle(self, event: str, data: str) -> None:
        if event == "meters":
            return
        try:
            d = json.loads(data)
        except ValueError:
            return
        if event == "state":
            self.config = d["config"]
        elif event == "info":
            self.info = d
        elif event == "watcher":
            self.watcher = d
            key = (d.get("on"), d.get("playing"), d.get("enabled"), round(d.get("level", 0) / 5))
            if key == self._last_watch:
                return
            self._last_watch = key
        else:
            return
        self._notify()

    # ------------------------------------------------------------ commands
    async def async_cmd(self, **payload: Any) -> None:
        async with self.session.post(f"{self.base}/api/cmd", json=payload, headers=self.headers, timeout=aiohttp.ClientTimeout(total=10)) as r:
            if r.status >= 400:
                _LOGGER.error("Scarlett ReMix command %s failed: %s", payload, await r.text())

    async def async_monitor(self, field: str, value: Any) -> None:
        await self.async_cmd(op="monitor", field=field, value=value)

    async def async_set_level(self, value: float) -> None:
        if self.config.get("monitor", {}).get("hw_control"):
            await self.async_monitor("hw_control", False)
        await self.async_monitor("level", value)
