"""Data update coordinator for Intelbras Allo."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import AlloAuthError, AlloDevice, AlloError, AlloMessage, MeariAlloClient
from .const import DOMAIN, MESSAGE_KINDS, RING_CROSS_SOURCE_SECONDS, SCAN_INTERVAL
from .push import AlloPush

_LOGGER = logging.getLogger(__name__)


class AlloCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Polls one device's shadow and newest cloud message on a fixed interval."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: MeariAlloClient,
        sn: str,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{sn}",
            update_interval=SCAN_INTERVAL,
            config_entry=entry,
        )
        self.client = client
        self.sn = sn
        self.device: AlloDevice | None = None
        # RTSP URL of the live video on this machine, set once the server runs.
        self.stream_url: str | None = None
        self.last_message: AlloMessage | None = None
        self._baseline_done = False
        self._event_listeners: list[Callable[[str], None]] = []
        self._push_ring_at: float | None = None
        self.push = AlloPush(hass, client, on_push=self._handle_push)
        self.push.add_listener(self._handle_push_ring)

    @callback
    def add_event_listener(self, listener: Callable[[str], None]) -> Callable[[], None]:
        """Call the listener with each event kind; return the remover."""
        self._event_listeners.append(listener)

        @callback
        def remove() -> None:
            if listener in self._event_listeners:
                self._event_listeners.remove(listener)

        return remove

    @callback
    def _emit(self, kind: str) -> None:
        """Tell every event listener about one event kind."""
        for listener in list(self._event_listeners):
            listener(kind)

    @callback
    def _handle_push_ring(self) -> None:
        """Remember the push ring and report it as a visitor."""
        self._push_ring_at = time.monotonic()
        self._emit("visitor")

    @callback
    def _handle_push(self) -> None:
        """Read the newest message soon after any push."""
        self.hass.async_create_task(self.async_request_refresh())

    @callback
    def _process_message(self, message: AlloMessage | None) -> None:
        """Turn a new cloud message into an event; history is never reported."""
        if not self._baseline_done:
            self._baseline_done = True
            self.last_message = message
            return
        if message is None:
            return
        if self.last_message is not None and message.time <= self.last_message.time:
            return
        self.last_message = message
        kind = MESSAGE_KINDS.get(message.code, "other")
        _LOGGER.debug("New message: type %s (%s)", message.code, kind)
        if (
            kind == "visitor"
            and self._push_ring_at is not None
            and time.monotonic() - self._push_ring_at < RING_CROSS_SOURCE_SECONDS
        ):
            # The live push already reported this ring.
            return
        self._emit(kind)

    async def _async_poll_messages(self) -> None:
        """Read the doorbell's newest message; reading it does not consume it."""
        try:
            if self.device is None:
                self.device = await self.client.async_get_device(self.sn)
            if self.device is None:
                return
            message = await self.client.async_get_latest_message(self.device.device_id)
        except AlloAuthError:
            raise
        except AlloError as err:
            _LOGGER.debug("Message poll failed: %s", err)
            return
        self._process_message(message)

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            data = await self.client.async_get_shadow(self.sn)
            await self._async_poll_messages()
            return data
        except AlloAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except AlloError as err:
            raise UpdateFailed(str(err)) from err
