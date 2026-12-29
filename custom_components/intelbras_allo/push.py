"""Live doorbell notifications from the Allo cloud, over MQTT."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable
from typing import Any

import paho.mqtt.client as mqtt
from homeassistant.core import HomeAssistant, callback
from homeassistant.util.ssl import client_context

from .api import AlloError, AlloPushConfig, MeariAlloClient
from .const import (
    PUSH_REFRESH_INTERVAL,
    PUSH_RETRY_SECONDS,
    RING_DEBOUNCE_SECONDS,
    RING_MSGIDS,
)

_LOGGER = logging.getLogger(__name__)


def is_ring(payload: bytes) -> bool:
    """Return True when the push reports the doorbell button being pressed."""
    try:
        raw = json.loads(payload)
    except ValueError:
        return False
    if not isinstance(raw, dict):
        return False
    params = raw.get("params")
    result = params.get("result") if isinstance(params, dict) else None
    if isinstance(result, dict) and isinstance(result.get("msg"), dict):
        result = result["msg"]
    if not isinstance(result, dict):
        return False
    try:
        return int(result.get("msgid")) in RING_MSGIDS
    except (TypeError, ValueError):
        return False


def _collect_ids(node: Any, found: list[str]) -> None:
    """Collect the scalar msgid and evt values from every nested dict and list."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("msgid", "evt") and isinstance(value, (str, int, float)):
                found.append(f"{key}={value!r}")
            _collect_ids(value, found)
    elif isinstance(node, list):
        for value in node:
            _collect_ids(value, found)


def describe(payload: bytes) -> str:
    """Summarize a push for debug logs: key names, event, msgid and evt only."""
    try:
        raw = json.loads(payload)
    except ValueError:
        return "not JSON"
    if not isinstance(raw, dict):
        return "not a JSON object"
    found: list[str] = []
    _collect_ids(raw, found)
    return f"keys={sorted(raw)} event={raw.get('event')!r} ids={found}"


class AlloPush:
    """Keeps a live MQTT subscription and tells listeners about doorbell presses."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: MeariAlloClient,
        on_push: Callable[[], None] | None = None,
    ) -> None:
        self._hass = hass
        self._client = client
        self._on_push = on_push
        self._listeners: list[Callable[[], None]] = []
        self._last_ring = 0.0

    @callback
    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call the listener on each ring; return a function that removes it."""
        self._listeners.append(listener)

        @callback
        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    @callback
    def _handle_message(self, payload: bytes) -> None:
        """Notify listeners of a ring, ignoring repeats within the debounce window."""
        _LOGGER.debug("Push received: %s", describe(payload))
        if self._on_push is not None:
            self._on_push()
        if not is_ring(payload):
            return
        now = time.monotonic()
        if self._last_ring and now - self._last_ring < RING_DEBOUNCE_SECONDS:
            return
        self._last_ring = now
        for listener in list(self._listeners):
            listener()

    async def async_run(self) -> None:
        """Keep the live subscription alive until the task is cancelled."""
        while True:
            try:
                config = await self._client.async_get_push_config()
            except AlloError as err:
                _LOGGER.warning("Live notifications unavailable: %s", err)
                await asyncio.sleep(PUSH_RETRY_SECONDS)
                continue
            rejected = await self._async_listen(config)
            if rejected:
                await asyncio.sleep(PUSH_RETRY_SECONDS)

    async def _async_listen(self, config: AlloPushConfig) -> bool:
        """Stay subscribed until the credentials are rejected or need renewal."""
        loop = self._hass.loop
        rejected = asyncio.Event()
        topic = (
            f"$bsssvr/iot/{config.client_id}/{config.client_id}"
            "/event/update/accepted"
        )

        def on_connect(
            client: mqtt.Client,
            _userdata: Any,
            _flags: mqtt.ConnectFlags,
            reason_code: mqtt.ReasonCode,
            _properties: mqtt.Properties | None,
        ) -> None:
            if reason_code.is_failure:
                _LOGGER.warning("Live notifications refused: %s", reason_code)
                loop.call_soon_threadsafe(rejected.set)
            else:
                client.subscribe(topic, qos=2)
                _LOGGER.debug("Subscribed to live notifications")

        def on_message(
            _client: mqtt.Client, _userdata: Any, message: mqtt.MQTTMessage
        ) -> None:
            loop.call_soon_threadsafe(self._handle_message, message.payload)

        mqtt_client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=config.client_id,
            protocol=mqtt.MQTTv311,
        )
        mqtt_client.username_pw_set(config.username, config.password)
        mqtt_client.tls_set_context(client_context())
        mqtt_client.reconnect_delay_set(min_delay=5, max_delay=300)
        mqtt_client.on_connect = on_connect
        mqtt_client.on_message = on_message
        try:
            mqtt_client.connect_async(config.host, config.port, keepalive=60)
            mqtt_client.loop_start()
            try:
                async with asyncio.timeout(PUSH_REFRESH_INTERVAL.total_seconds()):
                    await rejected.wait()
            except TimeoutError:
                return False
            return True
        finally:
            mqtt_client.disconnect()
            await self._hass.async_add_executor_job(mqtt_client.loop_stop)
