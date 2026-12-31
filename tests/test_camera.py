"""Tests for the camera still image cache and its background refresh."""

import asyncio
import inspect
import time
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from homeassistant.core import is_callback

from custom_components.intelbras_allo.camera import (
    THUMBNAIL_INTERVAL_SECONDS,
    AlloCamera,
)
from custom_components.intelbras_allo.entity import AlloEntity
from custom_components.intelbras_allo.hub import AlloStreamHub

GRAB = "custom_components.intelbras_allo.camera.async_get_image"
LOGGER = "custom_components.intelbras_allo.camera"
URL = "rtsp://x"
GRAB_ARGS = f"-rtsp_transport tcp -threads 1 -i {URL}"
TICK_TIME = datetime(2026, 12, 30, tzinfo=timezone.utc)


class TestAlloCameraImage(unittest.IsolatedAsyncioTestCase):
    """The still image is cached, refreshed by a timer, and kept when a grab fails."""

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
        """Set a cached image that is older than the refresh interval."""
        camera._image = image
        camera._image_time = time.monotonic() - THUMBNAIL_INTERVAL_SECONDS - 1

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

    def hold_grab(self) -> asyncio.Event:
        """Make the next grabs wait until the returned event is set."""
        release = asyncio.Event()

        async def slow_grab(*_args: object) -> bytes:
            await release.wait()
            return b"new"

        self.grab.side_effect = slow_grab
        return release

    async def tick(self, camera: AlloCamera) -> bool:
        """Run one timer tick, wait for its grab, and return whether it grabbed."""
        grabs_before = self.grab.await_count
        camera._async_tick(TICK_TIME)
        if camera._refresh_task is not None:
            await camera._refresh_task
        return self.grab.await_count > grabs_before

    async def test_adding_the_entity_starts_the_timer_and_a_grab(self) -> None:
        self.hold_grab()
        camera = self.make_camera()
        removers: list[object] = []
        camera.async_on_remove = removers.append
        unsubscribe = Mock()
        base_added = AsyncMock()

        with (
            patch.object(AlloEntity, "async_added_to_hass", base_added),
            patch(
                "custom_components.intelbras_allo.camera.async_track_time_interval",
                return_value=unsubscribe,
            ) as track,
        ):
            await camera.async_added_to_hass()

        base_added.assert_awaited_once()
        track.assert_called_once_with(
            camera.hass, camera._async_tick, timedelta(seconds=10)
        )
        await asyncio.sleep(0)
        self.assertEqual(self.grab.await_count, 1)
        self.assertIn(unsubscribe, removers)
        self.assertIn(camera._cancel_refresh, removers)

        running = camera._refresh_task
        for remove in removers:
            remove()
        unsubscribe.assert_called_once_with()
        with self.assertRaises(asyncio.CancelledError):
            await running
        self.assertTrue(running.cancelled())

    async def test_tick_is_a_callback(self) -> None:
        self.assertTrue(is_callback(AlloCamera._async_tick))

    async def test_tick_grabs_a_new_picture_without_a_request(self) -> None:
        camera = self.make_camera()
        camera._image = b"old"
        self.assertTrue(await self.tick(camera))
        self.grab.assert_awaited_once_with(camera.hass, GRAB_ARGS)
        self.assertEqual(camera._image, b"jpeg")

    async def test_tick_during_a_running_grab_starts_no_other(self) -> None:
        release = self.hold_grab()
        camera = self.make_camera()
        camera._async_tick(TICK_TIME)
        running = camera._refresh_task
        await asyncio.sleep(0)
        self.assertEqual(self.grab.await_count, 1)

        camera._async_tick(TICK_TIME)
        await asyncio.sleep(0)
        self.assertIs(camera._refresh_task, running)
        self.assertEqual(self.grab.await_count, 1)

        release.set()
        self.assertEqual(await running, b"new")
        self.assertEqual(camera._image, b"new")

    async def test_failed_grabs_skip_ticks_and_stop_growing_at_five(self) -> None:
        self.grab.side_effect = RuntimeError("rtsp://user:secret@host")
        camera = self.make_camera()
        camera._image = b"old"
        for failure_count, expected_skips in enumerate((1, 3, 5, 5), start=1):
            # This tick grabs, and the grab fails.
            self.assertTrue(await self.tick(camera))
            self.assertEqual(camera._failures, min(failure_count, 3))
            self.assertEqual(camera._ticks_to_skip, expected_skips)
            for _ in range(expected_skips):
                self.assertFalse(await self.tick(camera))
        self.assertEqual(camera._image, b"old")

    async def test_a_success_resets_to_grabbing_on_every_tick(self) -> None:
        self.grab.side_effect = RuntimeError("rtsp://user:secret@host")
        camera = self.make_camera()
        self.assertTrue(await self.tick(camera))  # fails: skips 1 tick
        self.assertFalse(await self.tick(camera))
        self.assertTrue(await self.tick(camera))  # fails: skips 3 ticks
        for _ in range(3):
            self.assertFalse(await self.tick(camera))

        self.grab.side_effect = None  # the next grab succeeds with b"jpeg"
        self.assertTrue(await self.tick(camera))
        self.assertEqual(camera._image, b"jpeg")
        self.assertEqual(camera._failures, 0)
        self.assertEqual(camera._ticks_to_skip, 0)
        for _ in range(3):
            self.assertTrue(await self.tick(camera))
            self.assertEqual(camera._ticks_to_skip, 0)

    async def test_empty_image_is_a_failure_and_keeps_the_picture(self) -> None:
        camera = self.make_camera()
        self.assertTrue(await self.tick(camera))
        self.assertEqual(camera._image, b"jpeg")

        self.grab.return_value = b""
        self.assertTrue(await self.tick(camera))
        self.assertIsNone(await camera._refresh_task)
        self.assertEqual(camera._failures, 1)
        self.assertEqual(camera._ticks_to_skip, 1)
        self.assertEqual(await camera.async_camera_image(), b"jpeg")

    def test_hub_idle_time_outlasts_the_thumbnail_interval(self) -> None:
        signature = inspect.signature(AlloStreamHub.__init__)
        idle_seconds = signature.parameters["idle_seconds"].default
        self.assertGreater(idle_seconds, THUMBNAIL_INTERVAL_SECONDS)


if __name__ == "__main__":
    unittest.main()
