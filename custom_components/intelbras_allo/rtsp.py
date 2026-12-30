"""Minimal RTSP 1.0 server for one doorbell camera.

Serves an H.264 video track (RTP payload type 96) and an optional G.711 mu-law
audio track (payload type 0) to ffmpeg, go2rtc and Dahua DVRs. Only asyncio streams
and sockets are used. Every stream comes from a FrameSource, and each PLAY
takes its own subscription.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import hmac
import logging
import re
import secrets
import struct
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol
from urllib.parse import urlsplit

from .p2p.media import MediaFrame

_LOGGER = logging.getLogger(__name__)

REALM = "intelbras_allo"
RTSP_METHODS = ("OPTIONS", "DESCRIBE", "SETUP", "PLAY", "TEARDOWN", "GET_PARAMETER")
_PUBLIC = ", ".join(RTSP_METHODS)
SESSION_TIMEOUT = 60
UDP_IDLE_TIMEOUT = 90.0
MAX_CONNECTIONS = 8
MAX_HEADER_BYTES = 8192
MAX_BODY_BYTES = 4096
MAX_WRITE_BUFFER = 4 * 1024 * 1024
MAX_PAYLOAD = 1400
RTCP_INTERVAL = 5.0
VIDEO_TRACK = 0
AUDIO_TRACK = 1
VIDEO_PAYLOAD_TYPE = 96
AUDIO_PAYLOAD_TYPE = 0
VIDEO_CLOCK_RATE = 90000
NTP_EPOCH_OFFSET = 2208988800
FU_A_TYPE = 28

_REASONS = {
    200: "OK",
    400: "Bad Request",
    401: "Unauthorized",
    404: "Not Found",
    405: "Method Not Allowed",
    454: "Session Not Found",
    455: "Method Not Valid in This State",
    461: "Unsupported Transport",
    500: "Internal Server Error",
    503: "Service Unavailable",
}
_AUTH_PARAM = re.compile(r'(\w+)=(?:"([^"]*)"|([^,\s]*))')


class FrameSource(Protocol):
    """Live media for one stream, as the RTSP server consumes it."""

    async def subscribe(self) -> asyncio.Queue[MediaFrame | None]:
        """Return a new queue; a None item means the stream has ended."""

    def unsubscribe(self, queue: asyncio.Queue[MediaFrame | None]) -> None:
        """Stop delivering frames to a queue returned by subscribe()."""

    async def parameter_sets(self) -> tuple[bytes, bytes] | None:
        """Return the (SPS, PPS) NAL units without start codes, or None."""


class _ProtocolError(Exception):
    """Malformed request; the connection is closed without a reply."""


def split_annexb(data: bytes) -> list[bytes]:
    """Split an Annex-B byte stream into NAL units without start codes."""
    starts: list[int] = []
    pos = data.find(b"\x00\x00\x01")
    while pos != -1:
        starts.append(pos + 3)
        pos = data.find(b"\x00\x00\x01", pos + 3)
    nals: list[bytes] = []
    for index, begin in enumerate(starts):
        end = starts[index + 1] - 3 if index + 1 < len(starts) else len(data)
        # Drop the leading zero of a 4-byte start code and trailing zero bytes.
        nal = data[begin:end].rstrip(b"\x00")
        if nal:
            nals.append(nal)
    return nals


def _fragment_nal(nal: bytes) -> list[bytes]:
    """Return one RTP payload for a small NAL, or FU-A fragments for a large one."""
    if len(nal) <= MAX_PAYLOAD:
        return [nal]
    indicator = (nal[0] & 0xE0) | FU_A_TYPE
    nal_type = nal[0] & 0x1F
    body = nal[1:]
    chunk = MAX_PAYLOAD - 2
    fragments: list[bytes] = []
    for offset in range(0, len(body), chunk):
        start = 0x80 if offset == 0 else 0
        end = 0x40 if offset + chunk >= len(body) else 0
        header = bytes((indicator, start | end | nal_type))
        fragments.append(header + body[offset : offset + chunk])
    return fragments


def h264_access_unit(data: bytes) -> list[tuple[bytes, bool]]:
    """Packetize one Annex-B access unit into (RTP payload, marker) pairs."""
    payloads: list[bytes] = []
    for nal in split_annexb(data):
        payloads.extend(_fragment_nal(nal))
    last = len(payloads) - 1
    return [(payload, index == last) for index, payload in enumerate(payloads)]


def build_sdp(sps: bytes, pps: bytes, audio: bool = True) -> str:
    """Build the SDP for one H.264 video track and an optional PCMU audio track."""
    profile_level_id = sps[1:4].hex().upper()
    sprop = (
        f"{base64.b64encode(sps).decode()},{base64.b64encode(pps).decode()}"
    )
    fmtp = (
        "packetization-mode=1;"
        f"profile-level-id={profile_level_id};"
        f"sprop-parameter-sets={sprop}"
    )
    lines = [
        "v=0",
        "o=- 0 0 IN IP4 127.0.0.1",
        "s=intelbras_allo",
        "t=0 0",
        "a=control:*",
        f"m=video 0 RTP/AVP {VIDEO_PAYLOAD_TYPE}",
        "c=IN IP4 0.0.0.0",
        f"a=rtpmap:{VIDEO_PAYLOAD_TYPE} H264/{VIDEO_CLOCK_RATE}",
        f"a=fmtp:{VIDEO_PAYLOAD_TYPE} {fmtp}",
        f"a=control:trackID={VIDEO_TRACK}",
    ]
    if audio:
        lines.extend(
            [
                f"m=audio 0 RTP/AVP {AUDIO_PAYLOAD_TYPE}",
                "c=IN IP4 0.0.0.0",
                f"a=rtpmap:{AUDIO_PAYLOAD_TYPE} PCMU/8000",
                f"a=control:trackID={AUDIO_TRACK}",
            ]
        )
    return "\r\n".join(lines) + "\r\n"


def sender_report(track: _Track, now: float) -> bytes:
    """Build an RTCP sender report that maps the track's RTP time to NTP time."""
    ntp = now + NTP_EPOCH_OFFSET
    seconds = int(ntp)
    fraction = int((ntp - seconds) * (1 << 32))
    return struct.pack(
        "!BBHIIIIII",
        0x80,
        200,
        6,
        track.ssrc,
        seconds & 0xFFFFFFFF,
        fraction & 0xFFFFFFFF,
        track.timestamp,
        track.packets & 0xFFFFFFFF,
        track.octets & 0xFFFFFFFF,
    )


def parse_transport(header: str) -> tuple[bool, int, int] | None:
    """Pick the first supported transport from a Transport header.

    Returns (is_udp, first, second): the interleaved RTP and RTCP channels for
    TCP, or the client RTP and RTCP ports for UDP. None means unsupported.
    """
    for candidate in header.split(","):
        proto, *params = [part.strip() for part in candidate.split(";")]
        options: dict[str, str] = {}
        for param in params:
            name, _, value = param.partition("=")
            options[name.strip().lower()] = value.strip()
        if "multicast" in options:
            continue
        if proto.upper() == "RTP/AVP/TCP" and "interleaved" in options:
            pair = _port_pair(options["interleaved"], 255)
            if pair is not None:
                return False, pair[0], pair[1]
        if proto.upper() in ("RTP/AVP", "RTP/AVP/UDP") and "client_port" in options:
            pair = _port_pair(options["client_port"], 65535)
            if pair is not None:
                return True, pair[0], pair[1]
    return None


def _port_pair(value: str, limit: int) -> tuple[int, int] | None:
    """Parse 'a-b' into two integers no larger than limit."""
    first, sep, second = value.partition("-")
    if not sep or not first.isdecimal() or not second.isdecimal():
        return None
    low, high = int(first), int(second)
    if low > limit or high > limit:
        return None
    return low, high


def _md5(text: str) -> str:
    """Hex MD5 digest, as RFC 2617 Digest requires."""
    return hashlib.md5(text.encode("utf-8"), usedforsecurity=False).hexdigest()


def digest_response(
    username: str, password: str, method: str, uri: str, nonce: str
) -> str:
    """Compute the RFC 2617 Digest response for MD5 without qop."""
    ha1 = _md5(f"{username}:{REALM}:{password}")
    ha2 = _md5(f"{method}:{uri}")
    return _md5(f"{ha1}:{nonce}:{ha2}")


def _equal(left: str, right: str) -> bool:
    """Compare two strings in constant time."""
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def _auth_params(header: str) -> dict[str, str]:
    """Parse the name=value pairs of an Authorization header."""
    params: dict[str, str] = {}
    for name, quoted, bare in _AUTH_PARAM.findall(header):
        params[name.lower()] = quoted or bare
    return params


def _split_url(url: str) -> tuple[str, int | None]:
    """Split rtsp://host/key/trackID=N into ('key', N); the track is optional."""
    path = urlsplit(url).path.strip("/")
    head, _, last = path.rpartition("/")
    if last.startswith("trackID="):
        track = last[len("trackID=") :]
        if track.isdecimal():
            return head, int(track)
    return path, None


def _interleave(channel: int, packet: bytes) -> bytes:
    """Frame a packet for the RTSP TCP connection ('$', channel, length)."""
    return b"$" + bytes((channel,)) + struct.pack("!H", len(packet)) + packet


def _reply(
    cseq: str,
    code: int,
    headers: Sequence[tuple[str, str]] = (),
    body: bytes = b"",
) -> bytes:
    """Serialize an RTSP response."""
    lines = [f"RTSP/1.0 {code} {_REASONS[code]}", f"CSeq: {cseq}"]
    lines.extend(f"{name}: {value}" for name, value in headers)
    if body:
        lines.append(f"Content-Length: {len(body)}")
    head = "\r\n".join(lines) + "\r\n\r\n"
    return head.encode("latin-1") + body


def _session_headers(session: _Session) -> list[tuple[str, str]]:
    """Session header for a reply."""
    return [("Session", f"{session.id};timeout={SESSION_TIMEOUT}")]


def _session_ok(session: _Session, request: _Request) -> bool:
    """True when the request's Session header, if present, names this session."""
    requested = request.headers.get("session")
    return requested is None or requested.split(";")[0].strip() == session.id


@dataclass(frozen=True)
class _Request:
    """A parsed RTSP request; the body is read and discarded."""

    method: str
    url: str
    headers: dict[str, str]

    @property
    def cseq(self) -> str:
        """CSeq value to echo; '0' when the client omitted it."""
        return self.headers.get("cseq", "0")


async def _read_request(reader: asyncio.StreamReader) -> _Request:
    """Read one request, skipping interleaved '$' frames sent by the client."""
    first = await reader.readexactly(1)
    while first == b"$":
        header = await reader.readexactly(3)
        (length,) = struct.unpack("!H", header[1:])
        await reader.readexactly(length)
        first = await reader.readexactly(1)
    rest = await reader.readuntil(b"\r\n\r\n")
    lines = (first + rest).decode("latin-1")[:-4].split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) != 3 or parts[2] != "RTSP/1.0":
        raise _ProtocolError("bad request line")
    headers: dict[str, str] = {}
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        if not sep or not name.strip():
            raise _ProtocolError("bad header line")
        headers[name.strip().lower()] = value.strip()
    length_text = headers.get("content-length", "0")
    if not length_text.isdecimal() or int(length_text) > MAX_BODY_BYTES:
        raise _ProtocolError("bad content length")
    if int(length_text):
        await reader.readexactly(int(length_text))
    return _Request(parts[0], parts[1], headers)


@dataclass
class _Track:
    """RTP and RTCP state of one track, and the transport it is sent over."""

    payload_type: int
    ssrc: int = field(default_factory=lambda: secrets.randbits(32))
    sequence: int = field(default_factory=lambda: secrets.randbits(16))
    timestamp: int = 0
    packets: int = 0
    octets: int = 0
    udp: bool = False
    channel: int | None = None
    rtcp_channel: int | None = None
    rtp_socket: asyncio.DatagramTransport | None = None
    rtcp_socket: asyncio.DatagramTransport | None = None
    peer: tuple[str, int] | None = None
    rtcp_peer: tuple[str, int] | None = None


class _Ignore(asyncio.DatagramProtocol):
    """Discards datagrams that reach a server-side UDP socket."""

    def datagram_received(self, data: bytes, addr: object) -> None:
        """Drop the datagram; client RTCP receiver reports arrive here."""


class _Session:
    """One RTSP session: its tracks, the media task and the UDP sockets."""

    def __init__(self, key: str, writer: asyncio.StreamWriter) -> None:
        self.id = secrets.token_hex(8)
        self.key = key
        self.writer = writer
        self.tracks: dict[int, _Track] = {}
        self.last_seen = time.monotonic()
        self.media: asyncio.Task[None] | None = None

    @property
    def udp(self) -> bool:
        """True when any track is carried over UDP."""
        return any(track.udp for track in self.tracks.values())

    def touch(self) -> None:
        """Record that the client made a request."""
        self.last_seen = time.monotonic()

    def start_media(self, source: FrameSource) -> None:
        """Start sending frames from the source to the client."""
        self.media = asyncio.create_task(self._play(source))

    async def stop_media(self) -> None:
        """Cancel the media task and wait until it has unsubscribed."""
        task, self.media = self.media, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def close(self) -> None:
        """Stop media and release the UDP sockets."""
        await self.stop_media()
        for track in self.tracks.values():
            if track.rtp_socket is not None:
                track.rtp_socket.close()
            if track.rtcp_socket is not None:
                track.rtcp_socket.close()
        self.tracks.clear()

    async def _play(self, source: FrameSource) -> None:
        """Run the media task; abort the client if the source fails."""
        try:
            queue = await source.subscribe()
        except Exception:
            _LOGGER.debug("RTSP frame source unavailable")
            self.writer.transport.abort()
            return
        rtcp = asyncio.create_task(self._rtcp_loop())
        try:
            await self._pump(queue)
            # The stream ended (None): close so the client reconnects.
            self.writer.close()
        except Exception:
            _LOGGER.debug("RTSP media stopped after an error")
            self.writer.transport.abort()
        finally:
            rtcp.cancel()
            source.unsubscribe(queue)

    async def _pump(self, queue: asyncio.Queue[MediaFrame | None]) -> None:
        """Send frames until the stream ends, the client drops or the buffer fills."""
        video = self.tracks.get(VIDEO_TRACK)
        audio = self.tracks.get(AUDIO_TRACK)
        first_ms: int | None = None
        video_started = False
        while True:
            frame = await queue.get()
            if frame is None:
                return
            if frame.kind == "video" and video is not None:
                if not video_started and not frame.keyframe:
                    continue
                video_started = True
                if first_ms is None:
                    first_ms = frame.timestamp_ms
                elapsed = (frame.timestamp_ms - first_ms) * VIDEO_CLOCK_RATE // 1000
                video.timestamp = elapsed & 0xFFFFFFFF
                for payload, marker in h264_access_unit(frame.data):
                    self._send_rtp(video, video.timestamp, marker, payload)
            elif frame.kind == "audio" and audio is not None:
                if video is not None and not video_started:
                    # Both tracks start together, so audio waits for the keyframe.
                    continue
                for start in range(0, len(frame.data), MAX_PAYLOAD):
                    chunk = frame.data[start : start + MAX_PAYLOAD]
                    self._send_rtp(audio, audio.timestamp, False, chunk)
                    audio.timestamp = (audio.timestamp + len(chunk)) & 0xFFFFFFFF
            if self.writer.transport.get_write_buffer_size() > MAX_WRITE_BUFFER:
                _LOGGER.debug("RTSP client too slow; dropping it")
                self.writer.transport.abort()
                return
            await asyncio.sleep(0)

    def _send_rtp(
        self, track: _Track, timestamp: int, marker: bool, payload: bytes
    ) -> None:
        """Wrap a payload in an RTP header and send it on the track's transport."""
        header = struct.pack(
            "!BBHII",
            0x80,
            (0x80 if marker else 0) | track.payload_type,
            track.sequence,
            timestamp,
            track.ssrc,
        )
        track.sequence = (track.sequence + 1) & 0xFFFF
        track.packets += 1
        track.octets += len(payload)
        packet = header + payload
        if track.udp:
            if track.rtp_socket is not None and track.peer is not None:
                track.rtp_socket.sendto(packet, track.peer)
        elif track.channel is not None:
            self.writer.write(_interleave(track.channel, packet))

    async def _rtcp_loop(self) -> None:
        """Send a sender report for every track at a fixed interval."""
        while True:
            now = time.time()
            for track in self.tracks.values():
                report = sender_report(track, now)
                if track.udp:
                    if track.rtcp_socket is not None and track.rtcp_peer is not None:
                        track.rtcp_socket.sendto(report, track.rtcp_peer)
                elif track.rtcp_channel is not None:
                    self.writer.write(_interleave(track.rtcp_channel, report))
            await asyncio.sleep(RTCP_INTERVAL)


class _Connection:
    """State of one TCP control connection."""

    def __init__(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self.reader = reader
        self.writer = writer
        self.nonce = secrets.token_hex(16)
        self.session: _Session | None = None
        self.closing = False

    async def close(self) -> None:
        """Close the session, if any, and the TCP connection."""
        if self.session is not None:
            await self.session.close()
            self.session = None
        self.writer.close()
        with contextlib.suppress(OSError):
            await self.writer.wait_closed()


class RtspServer:
    """Serve the given frame sources over RTSP on host:port."""

    def __init__(
        self,
        sources: Mapping[str, FrameSource],
        host: str,
        port: int,
        credentials: tuple[str, str] | None = None,
        audio: bool = True,
    ) -> None:
        self._sources = dict(sources)
        self._host = host
        self._requested_port = port
        self._credentials = credentials
        self._audio = audio
        self._server: asyncio.Server | None = None
        self._bound_port = port
        self._clients: set[asyncio.Task[None]] = set()

    @property
    def port(self) -> int:
        """The bound port; differs from the requested one when port is 0."""
        return self._bound_port

    async def start(self) -> None:
        """Bind the listener; raises OSError if the port is taken."""
        self._server = await asyncio.start_server(
            self._handle_client,
            self._host,
            self._requested_port,
            limit=MAX_HEADER_BYTES,
        )
        sockets = self._server.sockets
        if sockets:
            self._bound_port = int(sockets[0].getsockname()[1])

    async def stop(self) -> None:
        """Close the listener and every client; safe to call more than once."""
        server, self._server = self._server, None
        if server is None:
            return
        server.close()
        clients = list(self._clients)
        for task in clients:
            task.cancel()
        await asyncio.gather(*clients, return_exceptions=True)
        await server.wait_closed()

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """Serve one control connection until it closes or misbehaves."""
        task = asyncio.current_task()
        if task is None or len(self._clients) >= MAX_CONNECTIONS:
            writer.close()
            return
        self._clients.add(task)
        conn = _Connection(reader, writer)
        watchdog = asyncio.create_task(self._watch_idle(conn))
        try:
            await self._serve(conn)
        except Exception as error:
            # Malformed input or a socket error ends only this connection.
            _LOGGER.debug("RTSP client closed: %s", type(error).__name__)
        finally:
            watchdog.cancel()
            self._clients.discard(task)
            await conn.close()

    @staticmethod
    async def _watch_idle(conn: _Connection) -> None:
        """Close the connection when a UDP session has been quiet too long."""
        while True:
            await asyncio.sleep(5.0)
            session = conn.session
            if session is None or not session.udp:
                continue
            if time.monotonic() - session.last_seen > UDP_IDLE_TIMEOUT:
                _LOGGER.debug("RTSP UDP session idle; closing it")
                conn.writer.close()
                return

    async def _serve(self, conn: _Connection) -> None:
        """Answer requests in order until TEARDOWN or the client disconnects."""
        while not conn.closing:
            request = await _read_request(conn.reader)
            if conn.session is not None:
                conn.session.touch()
            conn.writer.write(await self._respond(conn, request))
            await conn.writer.drain()

    async def _respond(self, conn: _Connection, request: _Request) -> bytes:
        """Build the reply to one request and apply its side effects."""
        method = request.method
        if method not in RTSP_METHODS:
            return _reply(request.cseq, 405, [("Public", _PUBLIC)])
        if method == "OPTIONS":
            return _reply(request.cseq, 200, [("Public", _PUBLIC)])
        if not self._authorized(request, conn.nonce):
            challenge = f'Digest realm="{REALM}", nonce="{conn.nonce}"'
            return _reply(request.cseq, 401, [("WWW-Authenticate", challenge)])
        if method == "DESCRIBE":
            return await self._describe(request)
        if method == "SETUP":
            return await self._setup(conn, request)
        if method == "PLAY":
            return self._play(conn, request)
        if method == "TEARDOWN":
            return await self._teardown(conn, request)
        headers = (
            _session_headers(conn.session) if conn.session is not None else []
        )
        return _reply(request.cseq, 200, headers)

    def _authorized(self, request: _Request, nonce: str) -> bool:
        """Check Digest credentials; always True when none are configured."""
        if self._credentials is None:
            return True
        header = request.headers.get("authorization", "")
        if not header.lower().startswith("digest "):
            return False
        params = _auth_params(header)
        username, password = self._credentials
        expected = digest_response(
            username, password, request.method, params.get("uri", ""), nonce
        )
        ok = _equal(params.get("username", ""), username)
        ok &= _equal(params.get("realm", ""), REALM)
        ok &= _equal(params.get("nonce", ""), nonce)
        ok &= _equal(params.get("response", ""), expected)
        return ok

    async def _describe(self, request: _Request) -> bytes:
        """Answer DESCRIBE with the SDP of the stream named in the URL."""
        key, _ = _split_url(request.url)
        source = self._sources.get(key)
        if source is None:
            return _reply(request.cseq, 404)
        try:
            params = await source.parameter_sets()
        except Exception:
            _LOGGER.debug("RTSP parameter sets unavailable")
            params = None
        if params is None or len(params[0]) < 4 or not params[1]:
            return _reply(request.cseq, 503)
        base = request.url if request.url.endswith("/") else request.url + "/"
        body = build_sdp(params[0], params[1], self._audio).encode("ascii")
        headers = [("Content-Base", base), ("Content-Type", "application/sdp")]
        return _reply(request.cseq, 200, headers, body)

    async def _setup(self, conn: _Connection, request: _Request) -> bytes:
        """Add one track to the connection's session, creating it if needed."""
        key, track_id = _split_url(request.url)
        index = VIDEO_TRACK if track_id is None else track_id
        allowed = (VIDEO_TRACK, AUDIO_TRACK) if self._audio else (VIDEO_TRACK,)
        if key not in self._sources or index not in allowed:
            return _reply(request.cseq, 404)
        session = conn.session
        if "session" in request.headers and (
            session is None or not _session_ok(session, request)
        ):
            return _reply(request.cseq, 454)
        if session is not None:
            if session.media is not None:
                return _reply(request.cseq, 455)
            if session.key != key or index in session.tracks:
                return _reply(request.cseq, 400)
        spec = parse_transport(request.headers.get("transport", ""))
        if spec is None:
            return _reply(request.cseq, 461)
        if index == VIDEO_TRACK:
            track = _Track(VIDEO_PAYLOAD_TYPE)
        else:
            track = _Track(AUDIO_PAYLOAD_TYPE)
        try:
            transport = await self._open_transport(conn, track, spec)
        except OSError:
            _LOGGER.debug("RTSP could not open the UDP sockets")
            return _reply(request.cseq, 500)
        if transport is None:
            return _reply(request.cseq, 461)
        if session is None:
            session = _Session(key, conn.writer)
            conn.session = session
        session.tracks[index] = track
        session.touch()
        headers = [("Transport", transport), *_session_headers(session)]
        return _reply(request.cseq, 200, headers)

    async def _open_transport(
        self, conn: _Connection, track: _Track, spec: tuple[bool, int, int]
    ) -> str | None:
        """Attach the track to its transport and return the Transport reply."""
        udp, first, second = spec
        if not udp:
            track.channel, track.rtcp_channel = first, second
            return f"RTP/AVP/TCP;unicast;interleaved={first}-{second}"
        peername = conn.writer.get_extra_info("peername")
        if peername is None:
            return None
        host = str(peername[0])
        rtp_socket, rtp_port = await self._open_udp()
        try:
            rtcp_socket, rtcp_port = await self._open_udp()
        except OSError:
            rtp_socket.close()
            raise
        track.udp = True
        track.rtp_socket = rtp_socket
        track.rtcp_socket = rtcp_socket
        track.peer = (host, first)
        track.rtcp_peer = (host, second)
        return (
            f"RTP/AVP;unicast;client_port={first}-{second};"
            f"server_port={rtp_port}-{rtcp_port}"
        )

    async def _open_udp(self) -> tuple[asyncio.DatagramTransport, int]:
        """Bind an ephemeral UDP socket on the server host."""
        loop = asyncio.get_running_loop()
        transport, _ = await loop.create_datagram_endpoint(
            _Ignore, local_addr=(self._host, 0)
        )
        sockname = transport.get_extra_info("sockname")
        return transport, int(sockname[1])

    def _play(self, conn: _Connection, request: _Request) -> bytes:
        """Start the media task for the session's tracks."""
        session = conn.session
        if session is None or not _session_ok(session, request):
            return _reply(request.cseq, 454)
        if not session.tracks:
            return _reply(request.cseq, 455)
        if session.media is None:
            session.start_media(self._sources[session.key])
        session.touch()
        headers = [*_session_headers(session), ("Range", "npt=0.000-")]
        return _reply(request.cseq, 200, headers)

    @staticmethod
    async def _teardown(conn: _Connection, request: _Request) -> bytes:
        """Stop the session; the connection closes after this reply."""
        session = conn.session
        if session is None or not _session_ok(session, request):
            return _reply(request.cseq, 454)
        await session.close()
        conn.session = None
        conn.closing = True
        return _reply(request.cseq, 200)
