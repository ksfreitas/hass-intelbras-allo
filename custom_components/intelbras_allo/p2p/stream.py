# Adapted from Ha-CloudEdge-Meari (https://github.com/ajeanney/Ha-CloudEdge-Meari),
# MIT License, Copyright (c) 2026 Anthony Jeanney. See LICENSE in this folder.
"""Live H.264 video and G.711 audio over the legacy PPCS transport.

Ported from the community engine's PPCS session loop and its keyframe gate.
Only the PPCS path is kept: no MsgSvr, WebRTC, TURN or KCP. PPCS media records
are not encrypted, so no cipher is applied to them.
"""

from __future__ import annotations

import contextlib
import logging
import re
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any

from .media import MediaFrame
from .ppcs import (
    PPCS_MEDIA_AUDIO,
    PPCS_MEDIA_IFRAME,
    PPCS_MEDIA_PFRAME,
    PpcsMediaFrame,
    PpcsMediaFrameBuffer,
    PpcsTransport,
)
from .protocol import (
    VVP_CMD_HEARTBEAT,
    VVP_CMD_START_LIVE,
    VVP_CMD_STOP,
    build_vvp_packet,
)

_LOGGER = logging.getLogger(__name__)

CONTROL_CHANNEL = 0
MEDIA_CHANNEL = 1
VVP_STREAM_FLAG = 0
CONNECT_TIMEOUT_S = 75.0
WAKE_TIMEOUT_S = 75.0
WAKE_RETRY_S = 4.0
HEARTBEAT_S = 10.0
KEEPALIVE_S = 30.0
IDLE_RETRY_S = 5.0
IDLE_RECONNECT_S = 15.0
# Keyframes come every 2 s in HD and every 5 s in SD. Video this long without one
# can never be shown, so the session is stuck.
KEYFRAME_TIMEOUT_S = 30.0
# The transport pings every 2 s and the camera answers, so this long without any
# packet means the session is gone.
PEER_SILENCE_S = 8.0
POLL_S = 0.1
_NAL_IDR = 5
_START_CODE = re.compile(rb"\x00{2,3}\x01")


class PpcsError(Exception):
    """The PPCS stream cannot connect, lost its connection, or went silent."""


class PpcsStream:
    """One live session with a legacy PPCS camera or doorbell.

    Create one per session. run() blocks, and a stream object runs only once;
    create a new one to reconnect.
    """

    def __init__(
        self,
        record: Mapping[str, Any],
        stream_id: int,
        on_frame: Callable[[MediaFrame], None],
    ) -> None:
        """Store the device record, the VVP stream id and the frame callback."""
        self._record = dict(record)
        self._stream_id = int(stream_id)
        self._on_frame = on_frame
        self._stop_event = threading.Event()

    def run(self) -> None:
        """Connect, start the live stream and deliver frames until stopped.

        Returns normally after stop(). Raises PpcsError if the record lacks what
        PPCS needs, the camera cannot be reached, the connection is lost, the
        camera closes the session or stops answering, or the camera sends no
        video, goes idle, or sends video without keyframes. on_frame is called from
        this thread. Video starts at the first recovery keyframe.
        """
        if self._stop_event.is_set():
            return
        init_string, host_key, device_uuid = _credentials(self._record)
        try:
            transport = PpcsTransport(init_string, device_uuid)
        except (OSError, ValueError) as err:
            raise PpcsError("Could not set up the PPCS transport") from err
        session = _Session(
            transport,
            host_key,
            self._stream_id,
            self._on_frame,
            self._stop_event,
        )
        try:
            session.serve()
        except (OSError, RuntimeError, ValueError) as err:
            if self._stop_event.is_set():
                return
            raise PpcsError(f"PPCS session failed: {err}") from err
        finally:
            session.close()

    def stop(self) -> None:
        """Ask run() to return. Safe to call from any thread, more than once."""
        self._stop_event.set()


def _credentials(record: Mapping[str, Any]) -> tuple[str, str, str]:
    """Return the init string, host key and device UUID, or raise PpcsError.

    The error text never includes the host key or the init string.
    """
    init_string = str(record.get("p2pInitApp") or record.get("p2pInit") or "")
    host_key = str(record.get("hostKey") or "")
    device_uuid = str(record.get("deviceUUID") or "").strip()
    if not device_uuid:
        device_uuid = _uuid_from_sn(record.get("snNum"))
    if not init_string or not host_key or not device_uuid:
        raise PpcsError(
            "Device record lacks the PPCS init string, device UUID or host key"
        )
    return init_string, host_key, device_uuid


def _uuid_from_sn(sn: Any) -> str:
    """Derive the device UUID from snNum, as the community code does."""
    text = str(sn or "")
    if not text:
        return ""
    if len(text) == 9:
        return "0000000" + text
    return text[4:]


def _has_idr(access_unit: bytes) -> bool:
    """Return True if an Annex-B H.264 access unit holds an IDR slice (type 5)."""
    for match in _START_CODE.finditer(access_unit):
        end = match.end()
        if end < len(access_unit) and (access_unit[end] & 0x1F) == _NAL_IDR:
            return True
    return False


class _KeyframeGate:
    """Drop duplicate or backward video, and video before a recovery keyframe.

    Port of the community FrameSequenceTracker. The gate starts closed, so no
    video reaches the caller before the first recovery keyframe. It is armed again when
    START_LIVE is re-issued because the video went idle.
    """

    def __init__(self) -> None:
        self._last: int | None = None
        self._await_keyframe = True

    def require_keyframe(self) -> None:
        """Hold video back until the next recovery keyframe."""
        self._await_keyframe = True

    def should_drop(self, sequence: int, *, recovery: bool) -> bool:
        """Return True if this video unit must not be delivered."""
        if recovery:
            self._last = sequence
            self._await_keyframe = False
            return False
        if self._last is not None:
            delta = (sequence - self._last) & 0xFFFFFFFF
            if delta == 0 or delta > 0x80000000:
                return True
        self._last = sequence
        return self._await_keyframe


class _Session:
    """Control and media state for one live session over an open transport."""

    def __init__(
        self,
        transport: PpcsTransport,
        host_key: str,
        stream_id: int,
        on_frame: Callable[[MediaFrame], None],
        stop: threading.Event,
    ) -> None:
        self._transport = transport
        self._host_key = host_key
        self._stream_id = stream_id
        self._on_frame = on_frame
        self._stop = stop
        self._vvp_seq = 0
        self._live_started = False
        self._next_heartbeat = 0.0
        self._last_start_live = 0.0
        self._last_idle_start_live = 0.0
        self._last_video: float | None = None
        # Time of the last recovery keyframe, or of the first video before one.
        self._keyframe_seen = 0.0
        self._gate = _KeyframeGate()
        self._media = PpcsMediaFrameBuffer()

    def serve(self) -> None:
        """Connect, start the live stream and pump it until stop or failure."""
        peer = self._transport.connect(CONNECT_TIMEOUT_S, self._stop)
        if peer is None:
            return
        _LOGGER.info("Legacy PPCS stream connected (stream_id=%d)", self._stream_id)
        self._start_live("startup")
        started = time.monotonic()
        while not self._stop.is_set():
            for channel, data in self._transport.poll(POLL_S):
                if channel == MEDIA_CHANNEL:
                    for record in self._media.feed(data):
                        self._handle_media(record)
            if self._transport.closed_by_peer:
                raise PpcsError("PPCS camera closed the session")
            now = time.monotonic()
            if now - self._transport.last_heard > PEER_SILENCE_S:
                raise PpcsError("PPCS camera stopped answering")
            if self._live_started and now >= self._next_heartbeat:
                self._send(VVP_CMD_HEARTBEAT)
                self._next_heartbeat = now + HEARTBEAT_S

            if self._last_video is None:
                if now - started >= WAKE_TIMEOUT_S:
                    raise PpcsError("PPCS camera sent no video before wake timeout")
                if now - self._last_start_live >= WAKE_RETRY_S:
                    self._start_live("wake-retry")
                continue

            silence = now - self._last_video
            if (
                silence >= IDLE_RETRY_S
                and now - self._last_idle_start_live >= IDLE_RETRY_S
            ):
                self._start_live("idle")
                self._last_idle_start_live = now
                self._gate.require_keyframe()
            if silence >= IDLE_RECONNECT_S:
                raise PpcsError(f"PPCS camera video idle for {silence:.1f}s")
            waited = now - self._keyframe_seen
            if waited >= KEYFRAME_TIMEOUT_S:
                raise PpcsError(f"PPCS camera sent no keyframe for {waited:.1f}s")
            if now - self._last_start_live >= KEEPALIVE_S:
                # The camera keeps the sequence going, so video is not held back
                # here: waiting for the next keyframe froze the picture.
                self._start_live("keepalive")

    def close(self) -> None:
        """Send VVP STOP if the live stream started, then close the socket."""
        if self._live_started:
            self._live_started = False
            with contextlib.suppress(OSError, RuntimeError):
                self._send(VVP_CMD_STOP)
        self._transport.close()

    def _handle_media(self, record: PpcsMediaFrame) -> None:
        if record.frame_type == PPCS_MEDIA_AUDIO:
            self._on_frame(MediaFrame("audio", record.payload, record.timestamp_ms))
            return
        if record.frame_type not in (PPCS_MEDIA_IFRAME, PPCS_MEDIA_PFRAME):
            return
        idr = _has_idr(record.payload)
        recovery = record.frame_type == PPCS_MEDIA_IFRAME and idr
        now = time.monotonic()
        if recovery or self._last_video is None:
            self._keyframe_seen = now
        # Any video from the camera counts as live, even if the gate drops it.
        self._last_video = now
        if self._gate.should_drop(record.sequence, recovery=recovery):
            return
        self._on_frame(
            MediaFrame(
                "video",
                record.payload,
                record.timestamp_ms,
                keyframe=idr,
            )
        )

    def _start_live(self, reason: str) -> None:
        self._send(VVP_CMD_START_LIVE, stream_id=self._stream_id)
        self._live_started = True
        now = time.monotonic()
        self._last_start_live = now
        self._next_heartbeat = now + HEARTBEAT_S
        _LOGGER.debug("Sent VVP START_LIVE (%s)", reason)

    def _send(self, cmd: int, *, stream_id: int = 0) -> None:
        packet = build_vvp_packet(
            cmd,
            self._vvp_seq,
            self._host_key,
            stream_id=stream_id,
            stream_flag=VVP_STREAM_FLAG,
        )
        self._vvp_seq = (self._vvp_seq + 1) & 0xFFFFFFFF
        self._transport.send_channel(CONTROL_CHANNEL, packet)
