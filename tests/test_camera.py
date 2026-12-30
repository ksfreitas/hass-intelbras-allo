"""Tests for the camera still image cache and its background refresh."""

import asyncio
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from custom_components.intelbras_allo.camera import (
    THUMBNAIL_MAX_AGE_SECONDS,
    AlloCamera,
)

GRAB = "custom_components.intelbras_allo.camera.async_get_image"
LOGGER = "custom_components.intelbras_allo.camera"
URL = "rtsp://x"
GRAB_ARGS = f"-rtsp_transport tcp -threads 1 -i {URL}"


class TestAlloCameraImage(unittest.IsolatedAsyncioTestCase):
    """The still image is cached, and an old one is refreshed in the background."""

    def setUp(self) -> None:
        patcher = patch(GRAB, AsyncMock(return_value=b"jpeg"))
        self.grab = patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def make_camera() -> AlloCamera:
        coordinator = SimpleNamespace(
            sn="x",
            data={},
            config_entry=SimpleNamespace(title="t"),
            stream_url=URL,
        )
        camera = AlloCamera(coordinator)
        camera.hass = SimpleNamespace(
            async_create_background_task=lambda coro, name: asyncio.ensure_future(coro)
        )
        return camera

    @staticmethod
    def age_cache(camera: AlloCamera, image: bytes) -> None:
        """Set a cached image that is older than the maximum age."""
        camera._image = image
        camera._image_time = time.monotonic() - THUMBNAIL_MAX_AGE_SECONDS - 1

    async def test_first_request_waits_for_the_grab(self) -> None:
        camera = self.make_camera()
        self.assertEqual(await camera.async_camera_image(), b"jpeg")
        self.grab.assert_awaited_once_with(camera.hass, GRAB_ARGS)

    async def test_second_request_returns_the_cache(self) -> None:
        camera = self.make_camera()
        await camera.async_camera_image()
        self.assertEqual(await camera.async_camera_image(), b"jpeg")
        self.grab.assert_awaited_once()

    async def test_old_cache_is_served_while_one_refresh_runs(self) -> None:
        release = asyncio.Event()

        async def slow_grab(*_args: object) -> bytes:
            await release.wait()
            return b"new"

        self.grab.side_effect = slow_grab
        camera = self.make_camera()
        self.age_cache(camera, b"old")

        served = await asyncio.wait_for(
            asyncio.gather(camera.async_camera_image(), camera.async_camera_image()),
            timeout=1,
        )
        self.assertEqual(served, [b"old", b"old"])
        await asyncio.sleep(0)
        self.assertEqual(self.grab.await_count, 1)

        release.set()
        await camera._refresh_task
        self.assertEqual(await camera.async_camera_image(), b"new")
        self.assertEqual(self.grab.await_count, 1)

    async def test_failing_grab_keeps_the_old_image(self) -> None:
        self.grab.side_effect = RuntimeError("rtsp://user:secret@host")
        camera = self.make_camera()
        self.age_cache(camera, b"old")

        with self.assertLogs(LOGGER, level="DEBUG") as logs:
            self.assertEqual(await camera.async_camera_image(), b"old")
            self.assertIsNone(await camera._refresh_task)

        self.assertEqual(camera._image, b"old")
        self.assertEqual(
            logs.output, [f"DEBUG:{LOGGER}:Thumbnail grab failed: RuntimeError"]
        )

    async def test_no_url_returns_none(self) -> None:
        camera = self.make_camera()
        camera.coordinator.stream_url = None
        self.assertIsNone(await camera.async_camera_image())
        self.grab.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
