"""The Intelbras Allo integration."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any
from urllib.parse import quote

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import MeariAlloClient
from .const import (
    CONF_API_HOST,
    CONF_CAMERA_AUDIO,
    CONF_CAMERA_QUALITY,
    CONF_RTSP_EXPOSE,
    CONF_RTSP_PASSWORD,
    CONF_RTSP_PORT,
    CONF_RTSP_USERNAME,
    CONF_SN,
    CONF_USER_ID,
    CONF_USER_TOKEN,
    DEFAULT_CAMERA_AUDIO,
    DEFAULT_CAMERA_QUALITY,
    DEFAULT_RTSP_PORT,
    DOMAIN,
    RTSP_EXPOSED_HOST,
    RTSP_LOCAL_HOST,
    VIDEO_QUALITIES,
)
from .coordinator import AlloCoordinator
from .hub import AlloStreamHub
from .rtsp import RtspServer

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CAMERA,
    Platform.EVENT,
    Platform.SELECT,
    Platform.SENSOR,
]

type AlloConfigEntry = ConfigEntry[AlloCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: AlloConfigEntry) -> bool:
    """Set up Intelbras Allo from a config entry."""
    client = MeariAlloClient(
        async_get_clientsession(hass),
        entry.data[CONF_API_HOST],
        entry.data[CONF_USER_ID],
        entry.data[CONF_USER_TOKEN],
    )
    allo_coordinator = AlloCoordinator(hass, entry, client, entry.data[CONF_SN])
    await allo_coordinator.async_config_entry_first_refresh()
    entry.runtime_data = allo_coordinator
    device = allo_coordinator.device
    if device is not None and device.supports_video:
        await _async_start_video(entry, allo_coordinator)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(
        hass, allo_coordinator.push.async_run(), f"{DOMAIN}_push"
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AlloConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_start_video(
    entry: AlloConfigEntry, allo_coordinator: AlloCoordinator
) -> None:
    """Start the stream hubs and the RTSP server, then set the camera's URL."""
    client = allo_coordinator.client
    sn = allo_coordinator.sn
    quality = entry.options.get(CONF_CAMERA_QUALITY, DEFAULT_CAMERA_QUALITY)
    if quality not in VIDEO_QUALITIES:
        quality = DEFAULT_CAMERA_QUALITY

    async def get_record() -> Mapping[str, Any] | None:
        """Fetch the doorbell record for each upstream connection."""
        device = await client.async_get_device(sn)
        if device is None or not device.record:
            return None
        return device.record

    hubs = {
        quality: AlloStreamHub(get_record, quality) for quality in VIDEO_QUALITIES
    }
    started = await _async_start_server(entry.options, hubs)
    if started is None:
        for stream_hub in hubs.values():
            await stream_hub.close()
        return
    server, credentials = started

    async def stop_video() -> None:
        """Stop the server first, then close every stream hub."""
        try:
            await server.stop()
        finally:
            for open_hub in hubs.values():
                await open_hub.close()

    entry.async_on_unload(stop_video)
    allo_coordinator.stream_url = _stream_url(server.port, credentials, quality)


async def _async_start_server(
    options: Mapping[str, Any], hubs: Mapping[str, AlloStreamHub]
) -> tuple[RtspServer, tuple[str, str] | None] | None:
    """Start the RTSP server on the network if the user exposed it.

    Return the server and the credentials it uses, or None when no server can
    start. Exposing falls back to this machine only when the port is taken or
    the credentials are missing, so the video never goes out without a password.
    """
    audio = bool(options.get(CONF_CAMERA_AUDIO, DEFAULT_CAMERA_AUDIO))
    if options.get(CONF_RTSP_EXPOSE):
        port = int(options.get(CONF_RTSP_PORT, DEFAULT_RTSP_PORT))
        username = str(options.get(CONF_RTSP_USERNAME, "")).strip()
        password = str(options.get(CONF_RTSP_PASSWORD, ""))
        if not username or not password:
            _LOGGER.error(
                "Live video is not served on the network without credentials"
            )
        else:
            credentials = (username, password)
            server = RtspServer(
                hubs, RTSP_EXPOSED_HOST, port, credentials=credentials, audio=audio
            )
            try:
                await server.start()
            except OSError as err:
                _LOGGER.error(
                    "Live video port %s is unavailable (%s), serving locally",
                    port,
                    err,
                )
            else:
                return server, credentials
    local = RtspServer(hubs, RTSP_LOCAL_HOST, 0, audio=audio)
    try:
        await local.start()
    except OSError as err:
        _LOGGER.error("Could not start the live video server: %s", err)
        return None
    return local, None


def _stream_url(port: int, credentials: tuple[str, str] | None, quality: str) -> str:
    """Return the local RTSP URL of the given stream, with any credentials.

    The quality is "hd" (1080p) or "sd" (360p), and the URL ends with it.
    """
    user_info = ""
    if credentials is not None:
        username, password = credentials
        user_info = f"{quote(username, safe='')}:{quote(password, safe='')}@"
    return f"rtsp://{user_info}{RTSP_LOCAL_HOST}:{port}/{quality}"
