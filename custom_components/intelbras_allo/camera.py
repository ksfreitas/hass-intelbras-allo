"""Camera for Intelbras Allo: the live video from the local RTSP server."""

from __future__ import annotations

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.components.ffmpeg import async_get_image
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AlloConfigEntry
from .coordinator import AlloCoordinator
from .entity import AlloEntity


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

    async def stream_source(self) -> str | None:
        """Return the local RTSP URL of the live stream."""
        return self.coordinator.stream_url

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        """Grab a still image from the live stream with ffmpeg."""
        url = self.coordinator.stream_url
        if url is None:
            return None
        # haffmpeg appends extra_cmd after "-i", so input options go in the source.
        return await async_get_image(
            self.hass,
            f"-rtsp_transport tcp -i {url}",
            width=width,
            height=height,
        )
