"""Unit tests for the RTSP stream hub. The PPCS stream is replaced by a fake."""

import asyncio
from collections.abc import Callable
import threading
import unittest
from typing import Any
from unittest.mock import AsyncMock, patch

from custom_components.intelbras_allo.hub import (
    SUBSCRIBER_QUEUE_SIZE,
    AlloStreamHub,
)
from custom_components.intelbras_allo.p2p import MediaFrame, PpcsError

HUB_MODULE = "custom_components.intelbras_allo.hub"
RECORD: dict[str, Any] = {"deviceP2P": "ppcs"}

START = b"\x00\x00\x00\x01"
SPS = b"\x67\x42\x00\x1f"
PPS = b"\x68\xce\x3c\x80"
IDR_SLICE = b"\x65\x88\x84"
P_SLICE = b"\x41\x9a\x24"
KEYFRAME = START + SPS + START + PPS + START + IDR_SLICE
DELTA = START + P_SLICE


def video(data: bytes, keyframe: bool = False, timestamp_ms: int = 0) -> MediaFrame:
    """Build one video frame."""
    return MediaFrame(
        kind="video", data=data, timestamp_ms=timestamp_ms, keyframe=keyframe
    )


class FakePpcsStream:
    """Stands in for PpcsStream: run() emits the script from its own thread."""

    script: list[MediaFrame] = []
    created: list["FakePpcsStream"] = []
    error: BaseException | None = None

    def __init__(
        self,
        _record: dict[str, Any],
        stream_id: int,
        on_frame: Callable[[MediaFrame], None],
    ) -> None:
        self.stream_id = stream_id
        self._on_frame = on_frame
        self._script = list(FakePpcsStream.script)
        self._stop = threading.Event()
        self.stopped = threading.Event()
        FakePpcsStream.created.append(self)

    def run(self) -> None:
        for frame in self._script:
            self._on_frame(frame)
        if FakePpcsStream.error is not None:
            raise FakePpcsStream.error
        self._stop.wait(5)
        self.stopped.set()

    def stop(self) -> None:
        self._stop.set()


async def wait_until(predicate: Callable[[], bool]) -> None:
    """Poll until the predicate holds; fail after five seconds."""
    async with asyncio.timeout(5):
        while not predicate():
            await asyncio.sleep(0.01)


async def next_item(queue: asyncio.Queue[MediaFrame | None]) -> MediaFrame | None:
    """Return the next queue item, failing after five seconds."""
    return await asyncio.wait_for(queue.get(), timeout=5)


class TestAlloStreamHub(unittest.IsolatedAsyncioTestCase):
    """The hub starts and stops the upstream and gates video on keyframes."""

    def setUp(self) -> None:
        FakePpcsStream.script = []
        FakePpcsStream.created = []
        FakePpcsStream.error = None
        self.get_record = AsyncMock(return_value=RECORD)
        for target, replacement in (
            (f"{HUB_MODULE}.PpcsStream", FakePpcsStream),
            (f"{HUB_MODULE}.stream_ids", lambda record: {"hd": 1, "sd": 2}),
        ):
            patcher = patch(target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def make_hub(self, idle_seconds: float = 10.0) -> AlloStreamHub:
        """Create a hub for the HD stream that closes at the end of the test."""
        hub = AlloStreamHub(self.get_record, "hd", idle_seconds=idle_seconds)
        self.addAsyncCleanup(hub.close)
        return hub

    async def test_first_subscriber_starts_the_upstream(self) -> None:
        hub = self.make_hub()
        queue = await hub.subscribe()
        await wait_until(lambda: bool(FakePpcsStream.created))
        fake = FakePpcsStream.created[0]
        self.assertEqual(fake.stream_id, 1)
        await hub.subscribe()
        self.assertEqual(len(FakePpcsStream.created), 1)
        self.get_record.assert_awaited()
        hub.unsubscribe(queue)

    async def test_video_starts_at_the_next_keyframe(self) -> None:
        FakePpcsStream.script = [
            video(DELTA),
            video(DELTA),
            video(KEYFRAME, keyframe=True),
            video(DELTA),
        ]
        hub = self.make_hub()
        queue = await hub.subscribe()
        first = await next_item(queue)
        second = await next_item(queue)
        assert first is not None and second is not None
        self.assertTrue(first.keyframe)
        self.assertEqual(first.data, KEYFRAME)
        self.assertFalse(second.keyframe)
        self.assertEqual(second.data, DELTA)

    async def test_parameter_sets_come_from_the_keyframe(self) -> None:
        FakePpcsStream.script = [video(DELTA), video(KEYFRAME, keyframe=True)]
        hub = self.make_hub(idle_seconds=0.05)
        self.assertEqual(await hub.parameter_sets(), (SPS, PPS))
        # The second call reads the cache and starts no new upstream.
        self.assertEqual(await hub.parameter_sets(), (SPS, PPS))
        self.assertEqual(len(FakePpcsStream.created), 1)

    async def test_parameter_sets_give_up_without_a_keyframe(self) -> None:
        hub = self.make_hub(idle_seconds=0.05)
        with patch(f"{HUB_MODULE}.PARAMETER_SETS_TIMEOUT_SECONDS", 0.2):
            self.assertIsNone(await hub.parameter_sets())

    async def test_upstream_stops_after_the_idle_time(self) -> None:
        hub = self.make_hub(idle_seconds=0.05)
        queue = await hub.subscribe()
        await wait_until(lambda: bool(FakePpcsStream.created))
        fake = FakePpcsStream.created[0]
        hub.unsubscribe(queue)
        stopped = await asyncio.to_thread(fake.stopped.wait, 5)
        self.assertTrue(stopped)

    async def test_close_ends_every_queue(self) -> None:
        hub = self.make_hub()
        queue = await hub.subscribe()
        await wait_until(lambda: bool(FakePpcsStream.created))
        await hub.close()
        self.assertIsNone(await next_item(queue))
        self.assertTrue(FakePpcsStream.created[0].stopped.is_set())

    async def test_full_queue_resumes_at_the_next_keyframe(self) -> None:
        hub = self.make_hub()
        queue = await hub.subscribe()
        hub._deliver(video(KEYFRAME, keyframe=True))
        for _ in range(SUBSCRIBER_QUEUE_SIZE - 1):
            hub._deliver(video(DELTA))
        self.assertEqual(queue.qsize(), SUBSCRIBER_QUEUE_SIZE)
        # The queue is full: it is drained, and deltas wait for a keyframe.
        hub._deliver(video(DELTA))
        self.assertEqual(queue.qsize(), 0)
        hub._deliver(video(DELTA))
        self.assertEqual(queue.qsize(), 0)
        hub._deliver(video(KEYFRAME, keyframe=True))
        frame = await next_item(queue)
        assert frame is not None
        self.assertTrue(frame.keyframe)
        self.assertEqual(queue.qsize(), 0)

    async def test_late_subscriber_gets_the_cached_keyframe_then_waits(self) -> None:
        hub = self.make_hub()
        await hub.subscribe()
        hub._deliver(video(KEYFRAME, keyframe=True, timestamp_ms=1000))
        hub._deliver(video(DELTA, timestamp_ms=1040))
        hub._deliver(video(DELTA, timestamp_ms=1080))
        late = await hub.subscribe()
        cached = await next_item(late)
        assert cached is not None
        self.assertTrue(cached.keyframe)
        self.assertEqual(cached.data, KEYFRAME)
        # The keyframe is stamped with the time of the last video frame.
        self.assertEqual(cached.timestamp_ms, 1080)
        # Deltas are withheld: they depend on frames this subscriber never got.
        hub._deliver(video(DELTA, timestamp_ms=1120))
        self.assertTrue(late.empty())
        hub._deliver(video(KEYFRAME, keyframe=True, timestamp_ms=6000))
        frame = await next_item(late)
        assert frame is not None
        self.assertTrue(frame.keyframe)
        self.assertEqual(frame.timestamp_ms, 6000)

    async def test_idle_upstream_leaves_no_cached_keyframe(self) -> None:
        hub = self.make_hub(idle_seconds=0.05)
        queue = await hub.subscribe()
        await wait_until(lambda: bool(FakePpcsStream.created))
        old = FakePpcsStream.created[0]
        hub._deliver(video(KEYFRAME, keyframe=True, timestamp_ms=1000))
        hub.unsubscribe(queue)
        self.assertTrue(await asyncio.to_thread(old.stopped.wait, 5))
        await wait_until(lambda: hub._runner is not None and hub._runner.done())

        FakePpcsStream.script = [video(KEYFRAME, keyframe=True, timestamp_ms=9000)]
        late = await hub.subscribe()
        # Nothing is cached until the new upstream sends its own keyframe.
        self.assertTrue(late.empty())
        frame = await next_item(late)
        assert frame is not None
        self.assertEqual(frame.timestamp_ms, 9000)
        self.assertEqual(len(FakePpcsStream.created), 2)

    async def test_hub_logs_the_ppcs_error_message(self) -> None:
        FakePpcsStream.error = PpcsError("PPCS camera closed the session")
        hub = self.make_hub()
        with self.assertLogs(HUB_MODULE, "WARNING") as logs:
            queue = await hub.subscribe()
            await wait_until(lambda: len(logs.records) > 0)
        hub.unsubscribe(queue)
        self.assertIn("PPCS camera closed the session", logs.output[0])

    async def test_hub_logs_only_the_class_name_of_other_errors(self) -> None:
        FakePpcsStream.error = ValueError("hostKey=secret-value")
        hub = self.make_hub()
        with self.assertLogs(HUB_MODULE, "WARNING") as logs:
            queue = await hub.subscribe()
            await wait_until(lambda: len(logs.records) > 0)
        hub.unsubscribe(queue)
        self.assertIn("ValueError", logs.output[0])
        self.assertNotIn("secret-value", logs.output[0])


if __name__ == "__main__":
    unittest.main()
