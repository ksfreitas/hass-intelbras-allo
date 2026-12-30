"""Camera for Intelbras Allo: the live video from the local RTSP server."""

from __future__ import annotations

import asyncio
import logging
import time

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.components.ffmpeg import async_get_image
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AlloConfigEntry
from .const import DOMAIN
from .coordinator import AlloCoordinator
from .entity import AlloEntity

_LOGGER = logging.getLogger(__name__)

# A cached still older than this is refreshed in the background.
THUMBNAIL_MAX_AGE_SECONDS = 10


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlloConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the camera only when the live video is running."""
    coordinator = entry.runtime_data
    if coordinator.stream_url:
        async_add_entities([AlloCamera(coordinator)])


class AlloCamera(AlloEntity, Camera):
    """The doorbell's live video, served by the local RTSP server."""

    _attr_translation_key = "camera"
    _attr_supported_features = CameraEntityFeature.STREAM

    def __init__(self, coordinator: AlloCoordinator) -> None:
        super().__init__(coordinator, "camera")
        # CoordinatorEntity does not chain to Camera; it needs its own state.
        Camera.__init__(self)
        self._image: bytes | None = None
        self._image_time = 0.0
        self._refresh_task: asyncio.Task[bytes | None] | None = None

    async def async_added_to_hass(self) -> None:
        """Start the first grab so the picture is ready before anyone asks."""
        await super().async_added_to_hass()
        self._start_refresh()
        self.async_on_remove(self._cancel_refresh)

    async def stream_source(self) -> str | None:
        """Return the local RTSP URL of the live stream."""
        return self.coordinator.stream_url

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        """Return the cached still image, refreshing it when it is old."""
        if self._image is None:
            # Shield the grab so a cancelled request does not cancel it for others.
            return await asyncio.shield(self._start_refresh())
        if time.monotonic() - self._image_time > THUMBNAIL_MAX_AGE_SECONDS:
            # Serve the stale still now; the refresh replaces it when it lands.
            self._start_refresh()
        return self._image

    def _start_refresh(self) -> asyncio.Task[bytes | None]:
        """Return the running grab, or start one so concurrent requests share it."""
        if self._refresh_task is None or self._refresh_task.done():
            self._refresh_task = self.hass.async_create_background_task(
                self._async_grab(), f"{DOMAIN}_thumbnail"
            )
        return self._refresh_task

    def _cancel_refresh(self) -> None:
        """Cancel the grab that is still running, if any."""
        if self._refresh_task is not None:
            self._refresh_task.cancel()

    async def _async_grab(self) -> bytes | None:
        """Grab a still image from the live stream with ffmpeg."""
        url = self.coordinator.stream_url
        if url is None:
            return None
        # haffmpeg appends extra_cmd after "-i", so input options go in the source.
        try:
            # With several decoding threads ffmpeg holds back one frame per thread, so a
            # doorbell that sends only a keyframe every few seconds takes many seconds
            # to give one picture.
            image = await async_get_image(
                self.hass, f"-rtsp_transport tcp -threads 1 -i {url}"
            )
        except Exception as err:  # noqa: BLE001 - any failure means no picture
            # The URL holds the password, so log only the exception class.
            _LOGGER.debug("Thumbnail grab failed: %s", type(err).__name__)
            return None
        if not image:
            return None
        self._image = image
        self._image_time = time.monotonic()
        return image
