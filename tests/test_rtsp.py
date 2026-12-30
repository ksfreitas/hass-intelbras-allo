"""Tests for the RTSP server: SDP, packetization, the TCP exchange, auth, cleanup."""

import asyncio
import base64
import contextlib
import hashlib
import re
import struct
import unittest
from collections.abc import Callable, Sequence

from custom_components.intelbras_allo.p2p.media import MediaFrame
from custom_components.intelbras_allo.rtsp import (
    RtspServer,
    build_sdp,
    h264_access_unit,
    split_annexb,
)

SPS = bytes([0x67, 0x42, 0xC0, 0x1F, 0xDA, 0x01])
PPS = bytes([0x68, 0xCE, 0x3C, 0x80])
# A 5000-byte IDR slice without zero bytes, so start-code search stays simple.
IDR = bytes([0x65]) + bytes(1 + i % 255 for i in range(5000))
KEYFRAME = (
    b"\x00\x00\x00\x01" + SPS + b"\x00\x00\x01" + PPS + b"\x00\x00\x00\x01" + IDR
)
PFRAME = b"\x00\x00\x00\x01\x41\x01\x02"
AUDIO = b"\x7f" * 3000


class FakeSource:
    """A FrameSource whose frames are pushed by the test through its queues."""

    def __init__(self, params: tuple[bytes, bytes] | None = (SPS, PPS)) -> None:
        self.params = params
        self.queues: list[asyncio.Queue[MediaFrame | None]] = []
        self.unsubscribed: list[asyncio.Queue[MediaFrame | None]] = []

    async def subscribe(self) -> asyncio.Queue[MediaFrame | None]:
        queue: asyncio.Queue[MediaFrame | None] = asyncio.Queue()
        self.queues.append(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[MediaFrame | None]) -> None:
        self.unsubscribed.append(queue)

    async def parameter_sets(self) -> tuple[bytes, bytes] | None:
        return self.params


class RtspClient:
    """Minimal RTSP client that also collects interleaved '$' frames."""

    def __init__(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self.reader = reader
        self.writer = writer
        self.cseq = 0
        self.frames: list[tuple[int, bytes]] = []

    @classmethod
    async def connect(cls, port: int) -> "RtspClient":
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        return cls(reader, writer)

    async def close(self) -> None:
        self.writer.close()
        with contextlib.suppress(OSError):
            await self.writer.wait_closed()

    async def request(
        self, method: str, url: str, headers: Sequence[tuple[str, str]] = ()
    ) -> tuple[int, dict[str, str], bytes]:
        """Send a request and return (status, lower-case headers, body)."""
        self.cseq += 1
        lines = [f"{method} {url} RTSP/1.0", f"CSeq: {self.cseq}"]
        lines.extend(f"{name}: {value}" for name, value in headers)
        self.writer.write(("\r\n".join(lines) + "\r\n\r\n").encode())
        await self.writer.drain()
        first = await self.reader.readexactly(1)
        while first == b"$":
            await self._store_frame()
            first = await self.reader.readexactly(1)
        head = (first + await self.reader.readuntil(b"\r\n\r\n")).decode("latin-1")
        status_line, *header_lines = head[:-4].split("\r\n")
        reply: dict[str, str] = {}
        for line in header_lines:
            name, _, value = line.partition(":")
            reply[name.strip().lower()] = value.strip()
        body = b""
        if "content-length" in reply:
            body = await self.reader.readexactly(int(reply["content-length"]))
        return int(status_line.split(" ")[1]), reply, body

    async def next_frame(self, channel: int) -> bytes:
        """Return the next interleaved payload on a channel, buffering others."""
        while True:
            for index, (seen, data) in enumerate(self.frames):
                if seen == channel:
                    del self.frames[index]
                    return data
            if await self.reader.readexactly(1) != b"$":
                raise AssertionError("unexpected RTSP reply while waiting for media")
            await self._store_frame()

    async def _store_frame(self) -> None:
        """Read the rest of an interleaved frame whose '$' was already consumed."""
        channel, length = struct.unpack("!BH", await self.reader.readexactly(3))
        self.frames.append((channel, await self.reader.readexactly(length)))


def parse_rtp(packet: bytes) -> tuple[int, bool, int, bytes]:
    """Return (payload type, marker, RTP timestamp, payload) of an RTP packet."""
    first, second, _sequence, timestamp, _ssrc = struct.unpack("!BBHII", packet[:12])
    assert first == 0x80, "not an RTP version 2 packet"
    return second & 0x7F, bool(second & 0x80), timestamp, packet[12:]


def depacketize(payloads: list[bytes]) -> list[bytes]:
    """Rebuild NAL units from single-NAL and FU-A RTP payloads."""
    nals: list[bytearray] = []
    for payload in payloads:
        if payload[0] & 0x1F == 28:
            fu_header = payload[1]
            if fu_header & 0x80:
                nals.append(bytearray([(payload[0] & 0xE0) | (fu_header & 0x1F)]))
            nals[-1] += payload[2:]
        else:
            nals.append(bytearray(payload))
    return [bytes(nal) for nal in nals]


def digest_header(user: str, password: str, method: str, uri: str, nonce: str) -> str:
    """Build an Authorization header with an independent MD5 Digest calculation."""

    def md5(text: str) -> str:
        return hashlib.md5(text.encode(), usedforsecurity=False).hexdigest()

    ha1 = md5(f"{user}:intelbras_allo:{password}")
    ha2 = md5(f"{method}:{uri}")
    response = md5(f"{ha1}:{nonce}:{ha2}")
    return (
        f'Digest username="{user}", realm="intelbras_allo", nonce="{nonce}", '
        f'uri="{uri}", response="{response}"'
    )


async def wait_until(condition: Callable[[], bool]) -> None:
    """Poll until the condition holds, failing after about two seconds."""
    for _ in range(200):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not reached")


async def _read_to_eof(reader: asyncio.StreamReader) -> None:
    while await reader.read(65536):
        pass


class TestSdpAndPacketization(unittest.TestCase):
    """Pure functions: no sockets involved."""

    def test_sdp_describes_both_tracks(self) -> None:
        sdp = build_sdp(SPS, PPS)
        sprop = f"{base64.b64encode(SPS).decode()},{base64.b64encode(PPS).decode()}"
        for line in (
            "m=video 0 RTP/AVP 96",
            "a=rtpmap:96 H264/90000",
            "a=fmtp:96 packetization-mode=1;profile-level-id=42C01F;",
            f"sprop-parameter-sets={sprop}",
            "m=audio 0 RTP/AVP 0",
            "a=rtpmap:0 PCMU/8000",
            "a=control:trackID=0",
            "a=control:trackID=1",
        ):
            self.assertIn(line, sdp)

    def test_sdp_without_audio_has_only_the_video_track(self) -> None:
        sdp = build_sdp(SPS, PPS, audio=False)
        self.assertNotIn("m=audio", sdp)
        self.assertNotIn("a=control:trackID=1", sdp)
        self.assertIn("m=video 0 RTP/AVP 96", sdp)
        self.assertIn("a=control:trackID=0", sdp)

    def test_split_annexb_handles_three_and_four_byte_start_codes(self) -> None:
        data = b"\x00\x00\x00\x01" + SPS + b"\x00\x00\x01" + PPS + b"\x00\x00\x00\x01"
        self.assertEqual(split_annexb(data + IDR), [SPS, PPS, IDR])

    def test_large_nal_becomes_fu_a_and_reassembles(self) -> None:
        units = h264_access_unit(KEYFRAME)
        payloads = [payload for payload, _ in units]
        markers = [marker for _, marker in units]
        self.assertTrue(all(len(payload) <= 1400 for payload in payloads))
        self.assertEqual(markers, [False] * (len(units) - 1) + [True])
        self.assertTrue(payloads[-1][1] & 0x40, "last FU-A must set the end bit")
        self.assertEqual(depacketize(payloads), [SPS, PPS, IDR])


class TestRtspServer(unittest.IsolatedAsyncioTestCase):
    """Protocol behaviour over real loopback sockets, on port 0."""

    async def start_server(
        self,
        sources: dict[str, FakeSource],
        credentials: tuple[str, str] | None = None,
        audio: bool = True,
    ) -> RtspServer:
        server = RtspServer(sources, "127.0.0.1", 0, credentials, audio=audio)
        await server.start()
        self.addAsyncCleanup(server.stop)
        return server

    async def connect(self, server: RtspServer) -> RtspClient:
        client = await RtspClient.connect(server.port)
        self.addAsyncCleanup(client.close)
        return client

    async def play_video(
        self, client: RtspClient, url: str, with_audio: bool = False
    ) -> str:
        """SETUP the video track over TCP (and audio if asked), PLAY, return the id."""
        status, headers, _ = await client.request(
            "SETUP",
            f"{url}/trackID=0",
            [("Transport", "RTP/AVP/TCP;unicast;interleaved=0-1")],
        )
        self.assertEqual(status, 200)
        session = headers["session"].split(";")[0]
        if with_audio:
            status, _, _ = await client.request(
                "SETUP",
                f"{url}/trackID=1",
                [
                    ("Transport", "RTP/AVP/TCP;unicast;interleaved=2-3"),
                    ("Session", session),
                ],
            )
            self.assertEqual(status, 200)
        status, _, _ = await client.request("PLAY", url, [("Session", session)])
        self.assertEqual(status, 200)
        return session

    async def test_full_tcp_exchange_streams_video_and_audio(self) -> None:
        source = FakeSource()
        server = await self.start_server({"hd": source})
        client = await self.connect(server)
        url = f"rtsp://127.0.0.1:{server.port}/hd"

        status, headers, _ = await client.request("OPTIONS", url)
        self.assertEqual(status, 200)
        self.assertIn("PLAY", headers["public"])

        status, headers, body = await client.request("DESCRIBE", url)
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-type"], "application/sdp")
        self.assertTrue(headers["content-base"].startswith(url))
        self.assertIn(b"m=audio 0 RTP/AVP 0", body)

        status, headers, _ = await client.request(
            "SETUP",
            f"{url}/trackID=0",
            [("Transport", "RTP/AVP/TCP;unicast;interleaved=0-1")],
        )
        self.assertEqual(status, 200)
        self.assertIn("interleaved=0-1", headers["transport"])
        session = headers["session"].split(";")[0]
        self.assertIn("timeout=60", headers["session"])

        status, _, _ = await client.request(
            "SETUP",
            f"{url}/trackID=1",
            [
                ("Transport", "RTP/AVP/TCP;unicast;interleaved=2-3"),
                ("Session", session),
            ],
        )
        self.assertEqual(status, 200)

        status, _, _ = await client.request("PLAY", url, [("Session", session)])
        self.assertEqual(status, 200)
        await wait_until(lambda: len(source.queues) == 1)

        queue = source.queues[0]
        # A delta frame before the first keyframe must not be sent.
        queue.put_nowait(MediaFrame("video", PFRAME, 990))
        queue.put_nowait(MediaFrame("video", KEYFRAME, 1000, keyframe=True))
        queue.put_nowait(MediaFrame("audio", AUDIO, 1020))

        payloads: list[bytes] = []
        timestamps: set[int] = set()
        while True:
            payload_type, marker, timestamp, payload = parse_rtp(
                await client.next_frame(0)
            )
            self.assertEqual(payload_type, 96)
            timestamps.add(timestamp)
            payloads.append(payload)
            if marker:
                break
        self.assertEqual(timestamps, {0})
        self.assertEqual(depacketize(payloads), [SPS, PPS, IDR])

        audio: list[tuple[int, int, int]] = []
        for _ in range(3):
            payload_type, _, timestamp, payload = parse_rtp(
                await client.next_frame(2)
            )
            audio.append((payload_type, timestamp, len(payload)))
        self.assertEqual(audio, [(0, 0, 1400), (0, 1400, 1400), (0, 2800, 200)])

        status, _, _ = await client.request("TEARDOWN", url, [("Session", session)])
        self.assertEqual(status, 200)
        self.assertEqual(len(source.unsubscribed), 1)

    async def test_video_rtp_timestamps_advance_on_90khz_clock(self) -> None:
        source = FakeSource()
        server = await self.start_server({"hd": source})
        client = await self.connect(server)
        url = f"rtsp://127.0.0.1:{server.port}/hd"
        await self.play_video(client, url)
        await wait_until(lambda: len(source.queues) == 1)

        queue = source.queues[0]
        queue.put_nowait(MediaFrame("video", KEYFRAME, 1000, keyframe=True))
        queue.put_nowait(MediaFrame("video", PFRAME, 1200))

        access_units: list[int] = []
        for _ in range(2):
            timestamps: set[int] = set()
            marker = False
            while not marker:
                _, marker, timestamp, _ = parse_rtp(await client.next_frame(0))
                timestamps.add(timestamp)
            self.assertEqual(len(timestamps), 1)
            access_units.append(timestamps.pop())

        # 200 ms at the 90 kHz video clock is 18000 ticks.
        self.assertEqual(access_units[1] - access_units[0], 18000)

    async def test_unknown_path_returns_404(self) -> None:
        server = await self.start_server({"hd": FakeSource()})
        client = await self.connect(server)
        status, _, _ = await client.request(
            "DESCRIBE", f"rtsp://127.0.0.1:{server.port}/sd"
        )
        self.assertEqual(status, 404)

    async def test_describe_without_parameter_sets_returns_503(self) -> None:
        server = await self.start_server({"hd": FakeSource(params=None)})
        client = await self.connect(server)
        status, _, _ = await client.request(
            "DESCRIBE", f"rtsp://127.0.0.1:{server.port}/hd"
        )
        self.assertEqual(status, 503)

    async def test_unsupported_transport_returns_461(self) -> None:
        server = await self.start_server({"hd": FakeSource()})
        client = await self.connect(server)
        status, _, _ = await client.request(
            "SETUP",
            f"rtsp://127.0.0.1:{server.port}/hd/trackID=0",
            [("Transport", "RTP/AVP;multicast;destination=239.1.1.1;port=5000-5001")],
        )
        self.assertEqual(status, 461)

    async def test_digest_auth_challenges_then_accepts_correct_password(self) -> None:
        server = await self.start_server({"hd": FakeSource()}, ("admin", "secret"))
        client = await self.connect(server)
        url = f"rtsp://127.0.0.1:{server.port}/hd"

        status, _, _ = await client.request("OPTIONS", url)
        self.assertEqual(status, 200)

        status, headers, _ = await client.request("DESCRIBE", url)
        self.assertEqual(status, 401)
        challenge = headers["www-authenticate"]
        self.assertIn('realm="intelbras_allo"', challenge)
        match = re.search(r'nonce="([^"]+)"', challenge)
        self.assertIsNotNone(match)
        assert match is not None
        nonce = match.group(1)

        bad = digest_header("admin", "wrong", "DESCRIBE", url, nonce)
        status, _, _ = await client.request("DESCRIBE", url, [("Authorization", bad)])
        self.assertEqual(status, 401)

        good = digest_header("admin", "secret", "DESCRIBE", url, nonce)
        status, _, body = await client.request(
            "DESCRIBE", url, [("Authorization", good)]
        )
        self.assertEqual(status, 200)
        self.assertIn(b"m=video", body)

    async def test_unsubscribes_when_client_disconnects(self) -> None:
        source = FakeSource()
        server = await self.start_server({"hd": source})
        client = await self.connect(server)
        url = f"rtsp://127.0.0.1:{server.port}/hd"
        await self.play_video(client, url)
        await wait_until(lambda: len(source.queues) == 1)

        await client.close()
        await wait_until(lambda: len(source.unsubscribed) == 1)
        self.assertIs(source.unsubscribed[0], source.queues[0])

    async def test_audio_before_the_first_keyframe_is_not_sent(self) -> None:
        source = FakeSource()
        server = await self.start_server({"hd": source})
        client = await self.connect(server)
        url = f"rtsp://127.0.0.1:{server.port}/hd"
        await self.play_video(client, url, with_audio=True)
        await wait_until(lambda: len(source.queues) == 1)

        queue = source.queues[0]
        queue.put_nowait(MediaFrame("audio", b"\x01" * 100, 990))
        queue.put_nowait(MediaFrame("video", PFRAME, 1000))
        queue.put_nowait(MediaFrame("video", KEYFRAME, 1010, keyframe=True))
        queue.put_nowait(MediaFrame("audio", AUDIO, 1020))

        marker = False
        while not marker:
            _, marker, _, _ = parse_rtp(await client.next_frame(0))
        # The 100-byte audio sent before the keyframe is dropped, so the first
        # audio packet is the first chunk of AUDIO, at timestamp 0.
        payload_type, _, timestamp, payload = parse_rtp(await client.next_frame(2))
        self.assertEqual((payload_type, timestamp), (0, 0))
        self.assertEqual(payload, b"\x7f" * 1400)

    async def test_audio_off_refuses_the_audio_track_and_plays_video(self) -> None:
        source = FakeSource()
        server = await self.start_server({"hd": source}, audio=False)
        client = await self.connect(server)
        url = f"rtsp://127.0.0.1:{server.port}/hd"

        status, _, _ = await client.request(
            "SETUP",
            f"{url}/trackID=1",
            [("Transport", "RTP/AVP/TCP;unicast;interleaved=2-3")],
        )
        self.assertEqual(status, 404)

        await self.play_video(client, url)
        await wait_until(lambda: len(source.queues) == 1)
        queue = source.queues[0]
        queue.put_nowait(MediaFrame("video", KEYFRAME, 1000, keyframe=True))
        payloads: list[bytes] = []
        marker = False
        while not marker:
            _, marker, _, payload = parse_rtp(await client.next_frame(0))
            payloads.append(payload)
        self.assertEqual(depacketize(payloads), [SPS, PPS, IDR])

    async def test_none_in_queue_closes_the_session(self) -> None:
        source = FakeSource()
        server = await self.start_server({"hd": source})
        client = await self.connect(server)
        url = f"rtsp://127.0.0.1:{server.port}/hd"
        await self.play_video(client, url)
        await wait_until(lambda: len(source.queues) == 1)

        source.queues[0].put_nowait(None)
        await asyncio.wait_for(_read_to_eof(client.reader), timeout=2)
        await wait_until(lambda: len(source.unsubscribed) == 1)


if __name__ == "__main__":
    unittest.main()
