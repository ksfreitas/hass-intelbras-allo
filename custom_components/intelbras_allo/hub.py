"""Share one PPCS video stream per quality among the RTSP clients.

The upstream connection runs only while somebody is subscribed. Each PpcsStream
runs on its own daemon thread, and its frames are handed to the event loop with
call_soon_threadsafe. Nothing here imports Home Assistant.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
import contextlib
from dataclasses import replace
import logging
import threading
from typing import Any

from .p2p import MediaFrame, PpcsError, PpcsStream, stream_ids

_LOGGER = logging.getLogger(__name__)

type FrameQueue = asyncio.Queue[MediaFrame | None]

SUBSCRIBER_QUEUE_SIZE = 300
RECONNECT_MIN_SECONDS = 2.0
RECONNECT_MAX_SECONDS = 30.0
PARAMETER_SETS_TIMEOUT_SECONDS = 10.0
CLOSE_JOIN_SECONDS = 5.0

# H.264 NAL unit types of the parameter sets, and the Annex B start code.
_NAL_SPS = 7
_NAL_PPS = 8
_NAL_TYPE_MASK = 0x1F
_START_CODE = b"\x00\x00\x01"


def _split_annex_b(access_unit: bytes) -> list[bytes]:
    """Split an Annex B access unit into NAL units without their start codes."""
    start = access_unit.find(_START_CODE)
    if start < 0:
        return [access_unit] if access_unit else []
    units: list[bytes] = []
    while start >= 0:
        begin = start + len(_START_CODE)
        following = access_unit.find(_START_CODE, begin)
        end = len(access_unit) if following < 0 else following
        # Zero bytes just before a start code belong to its 4-byte form.
        unit = access_unit[begin:end].rstrip(b"\x00")
        if unit:
            units.append(unit)
        start = following
    return units


def _call_in_loop(
    loop: asyncio.AbstractEventLoop, callback: Callable[..., None], *args: Any
) -> None:
    """Run a callback on the loop from another thread; a closed loop is ignored."""
    # the loop is closed, so nobody is listening
    with contextlib.suppress(RuntimeError):
        loop.call_soon_threadsafe(callback, *args)


def _settle(
    outcome: asyncio.Future[BaseException | None], error: BaseException | None
) -> None:
    """Record how one upstream run ended. Runs on the loop."""
    if not outcome.done():
        outcome.set_result(error)


def _drain(queue: FrameQueue) -> None:
    """Remove every frame waiting in a subscriber queue."""
    while True:
        try:
            queue.get_nowait()
        except asyncio.QueueEmpty:
            return


class AlloStreamHub:
    """One video quality of one doorbell, shared by any number of subscribers.

    It implements the FrameSource protocol of the RTSP server. A subscriber
    receives video only from a keyframe on, so no client starts on a delta frame.
    A new subscriber gets the cached keyframe of the running upstream at once,
    stamped with the time of the latest video frame, so it does not wait for the
    next keyframe interval. Its live video still starts at the next keyframe. The
    cached keyframe is dropped when the upstream ends.
    """

    def __init__(
        self,
        get_record: Callable[[], Awaitable[Mapping[str, Any] | None]],
        quality: str,
        # The upstream must stay longer than the 10 s interval of the camera
        # thumbnail, or it would reconnect between two grabs.
        idle_seconds: float = 30.0,
    ) -> None:
        self._get_record = get_record
        self._quality = quality
        self._idle_seconds = idle_seconds
        self._loop: asyncio.AbstractEventLoop | None = None
        # Each subscriber maps to True while it waits for the next keyframe.
        self._subscribers: dict[FrameQueue, bool] = {}
        self._runner: asyncio.Task[None] | None = None
        self._idle_handle: asyncio.TimerHandle | None = None
        self._stream: PpcsStream | None = None
        self._thread: threading.Thread | None = None
        self._session_delivered = False
        self._sps: bytes | None = None
        self._pps: bytes | None = None
        # Last keyframe of the running upstream, and time of the last video frame.
        self._keyframe: MediaFrame | None = None
        self._video_ms: int = 0
        self._parameters_ready = asyncio.Event()
        self._closed = False

    async def subscribe(self) -> FrameQueue:
        """Return a queue of frames and start the upstream if it is not running.

        If a keyframe is cached, the queue starts with it. The queue ends with None
        when the hub is closed.
        """
        queue: FrameQueue = asyncio.Queue(maxsize=SUBSCRIBER_QUEUE_SIZE)
        if self._closed:
            queue.put_nowait(None)
            return queue
        loop = asyncio.get_running_loop()
        self._loop = loop
        # The subscriber still waits for the next keyframe before live video.
        self._subscribers[queue] = True
        if self._keyframe is not None:
            queue.put_nowait(replace(self._keyframe, timestamp_ms=self._video_ms))
        self._cancel_idle()
        if self._runner is None or self._runner.done():
            self._runner = loop.create_task(
                self._run(), name=f"allo-{self._quality}-stream"
            )
        return queue

    def unsubscribe(self, queue: FrameQueue) -> None:
        """Drop a subscriber. The upstream stops idle_seconds after the last one."""
        if self._subscribers.pop(queue, None) is None:
            return
        if not self._subscribers and self._loop is not None and not self._closed:
            self._cancel_idle()
            self._idle_handle = self._loop.call_later(
                self._idle_seconds, self._stop_upstream
            )

    async def parameter_sets(self) -> tuple[bytes, bytes] | None:
        """Return the cached (SPS, PPS), waiting for a keyframe if none is cached.

        Returns None when no keyframe brings both parameter sets in time.
        """
        if self._sps is not None and self._pps is not None:
            return self._sps, self._pps
        if self._closed:
            return None
        queue = await self.subscribe()
        try:
            async with asyncio.timeout(PARAMETER_SETS_TIMEOUT_SECONDS):
                await self._parameters_ready.wait()
        except TimeoutError:
            return None
        finally:
            self.unsubscribe(queue)
        if self._sps is None or self._pps is None:
            return None
        return self._sps, self._pps

    async def close(self) -> None:
        """Stop the upstream, cancel the runner and end every subscriber's queue."""
        self._closed = True
        self._cancel_idle()
        self._parameters_ready.set()
        stream = self._stream
        if stream is not None:
            stream.stop()
        runner = self._runner
        self._runner = None
        if runner is not None and not runner.done():
            runner.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await runner
        thread = self._thread
        self._thread = None
        if thread is not None and thread.is_alive():
            await asyncio.to_thread(thread.join, CLOSE_JOIN_SECONDS)
            if thread.is_alive():
                _LOGGER.warning("The %s video thread did not stop", self._quality)
        for queue in self._subscribers:
            _drain(queue)
            queue.put_nowait(None)
        self._subscribers.clear()

    async def _run(self) -> None:
        """Keep the upstream connected while there are subscribers.

        A session that ends while subscribers remain is retried after a backoff
        that doubles up to RECONNECT_MAX_SECONDS. A session that delivered video
        resets the backoff. A PpcsError is logged with its message, which never
        holds a secret; any other error is logged by class name only.
        """
        delay = RECONNECT_MIN_SECONDS
        while self._subscribers and not self._closed:
            self._session_delivered = False
            try:
                error: BaseException | None = await self._session()
            except Exception as err:  # noqa: BLE001 - the runner must not die
                error = err
            if error is not None:
                # A PpcsError message says why the stream ended, and holds no secret.
                if isinstance(error, PpcsError):
                    reason = str(error)
                else:
                    reason = type(error).__name__
                _LOGGER.warning(
                    "The %s video stream stopped: %s",
                    self._quality,
                    reason,
                )
            if not self._subscribers or self._closed:
                break
            if self._session_delivered:
                delay = RECONNECT_MIN_SECONDS
            _LOGGER.debug("Reconnecting the %s video in %s s", self._quality, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, RECONNECT_MAX_SECONDS)

    async def _session(self) -> BaseException | None:
        """Run one upstream connection to its end and return its error, if any."""
        loop = asyncio.get_running_loop()
        record = await self._get_record()
        if record is None:
            raise LookupError("the device is not listed")
        if not self._subscribers or self._closed:
            return None
        stream = PpcsStream(
            record,
            stream_ids(record)[self._quality],
            lambda frame: _call_in_loop(loop, self._deliver, frame),
        )
        outcome: asyncio.Future[BaseException | None] = loop.create_future()

        def run_stream() -> None:
            error: BaseException | None = None
            try:
                stream.run()
            except BaseException as err:  # noqa: BLE001 - always reported below
                error = err
            finally:
                _call_in_loop(loop, _settle, outcome, error)

        thread = threading.Thread(
            target=run_stream, name=f"allo-{self._quality}-ppcs", daemon=True
        )
        self._stream = stream
        self._thread = thread
        thread.start()
        try:
            return await outcome
        except asyncio.CancelledError:
            stream.stop()
            raise
        finally:
            self._stream = None
            # The upstream is gone, so its cached picture must not reach new clients.
            self._keyframe = None

    def _deliver(self, frame: MediaFrame) -> None:
        """Pass one frame from the upstream to the subscribers. Runs on the loop."""
        if self._closed:
            return
        self._session_delivered = True
        is_video = frame.kind == "video"
        if is_video:
            self._video_ms = frame.timestamp_ms
        if is_video and frame.keyframe:
            self._keyframe = frame
            self._remember_parameter_sets(frame.data)
        for queue, waiting in list(self._subscribers.items()):
            if is_video and waiting and not frame.keyframe:
                continue
            if queue.full():
                # The client fell behind: drop what it holds and resume at a keyframe.
                _drain(queue)
                waiting = True
                if is_video and not frame.keyframe:
                    self._subscribers[queue] = True
                    continue
            queue.put_nowait(frame)
            if is_video:
                waiting = False
            self._subscribers[queue] = waiting

    def _remember_parameter_sets(self, access_unit: bytes) -> None:
        """Keep the SPS and PPS NAL units that a keyframe carries."""
        for unit in _split_annex_b(access_unit):
            nal_type = unit[0] & _NAL_TYPE_MASK
            if nal_type == _NAL_SPS:
                self._sps = unit
            elif nal_type == _NAL_PPS:
                self._pps = unit
        if self._sps is not None and self._pps is not None:
            self._parameters_ready.set()

    def _stop_upstream(self) -> None:
        """Stop the upstream connection, if nobody has subscribed in the meantime."""
        self._idle_handle = None
        if self._subscribers or self._stream is None:
            return
        self._stream.stop()

    def _cancel_idle(self) -> None:
        """Cancel a pending idle stop."""
        if self._idle_handle is not None:
            self._idle_handle.cancel()
            self._idle_handle = None
