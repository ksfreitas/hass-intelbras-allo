"""Tests for the legacy PPCS port. They open no sockets and need no camera."""

import json
import os
import time
import unittest
from unittest import mock

from custom_components.intelbras_allo.p2p import (
    MediaFrame,
    PpcsError,
    PpcsStream,
    stream_ids,
)
from custom_components.intelbras_allo.p2p import stream as stream_module
from custom_components.intelbras_allo.p2p.ppcs import (
    _PPCS_TABLE,
    PPCS_CLOSE,
    PPCS_MEDIA_HEADER_SIZE,
    PPCS_MEDIA_IFRAME,
    PPCS_MEDIA_MAX_DATA,
    PpcsMediaFrameBuffer,
    PpcsTransport,
    _cipher_state,
    decrypt_ppcs_packet,
    encrypt_ppcs_packet,
)

KEY = b"0123456789abcdefABCDEFxyz"


def _media_record(
    frame_type: int, sequence: int, timestamp_ms: int, payload: bytes
) -> bytes:
    header = bytearray(PPCS_MEDIA_HEADER_SIZE)
    header[0:4] = sequence.to_bytes(4, "little")
    header[16] = frame_type
    header[20:24] = timestamp_ms.to_bytes(4, "little")
    header[28:32] = len(payload).to_bytes(4, "little")
    return bytes(header) + payload


def _transport(*, closed: bool = False, silence: float = 0.0) -> mock.MagicMock:
    """Return a PpcsTransport stand-in with a confirmed peer, silent for a while."""
    transport = mock.MagicMock()
    transport.connect.return_value = ("192.0.2.10", 32100)
    transport.poll.return_value = []
    transport.closed_by_peer = closed
    transport.last_heard = time.monotonic() - silence
    return transport


class TestCipher(unittest.TestCase):
    def test_round_trip(self) -> None:
        data = bytes(range(256)) * 3
        encrypted = encrypt_ppcs_packet(data, KEY)
        self.assertNotEqual(encrypted, data)
        self.assertEqual(decrypt_ppcs_packet(encrypted, KEY), data)

    def test_wrong_key_does_not_decrypt(self) -> None:
        data = b"\xf1\x00\x00\x00"
        encrypted = encrypt_ppcs_packet(data, KEY)
        self.assertNotEqual(decrypt_ppcs_packet(encrypted, b"another key"), data)

    def test_matches_byte_by_byte_reference(self) -> None:
        def reference(data: bytes, key: bytes) -> bytes:
            state = _cipher_state(key)
            out = bytearray()
            previous = 0
            for value in data:
                out.append(value ^ _PPCS_TABLE[(previous + state[previous & 3]) & 0xFF])
                previous = value
            return bytes(out)

        for key in (KEY, bytes(range(1, 33))):
            for length in (0, 1, 2, 7, 1032):
                data = os.urandom(length)
                with self.subTest(key=key, length=length):
                    self.assertEqual(
                        decrypt_ppcs_packet(data, key), reference(data, key)
                    )


class TestMediaFrameBuffer(unittest.TestCase):
    def test_reassembles_records_split_across_feeds(self) -> None:
        first = _media_record(0xF0, 7, 1000, b"\x00\x00\x00\x01\x65abc")
        second = _media_record(0xFA, 8, 1040, b"\xff" * 160)
        buffer = PpcsMediaFrameBuffer()
        self.assertEqual(buffer.feed(first[:20]), [])

        frames = buffer.feed(first[20:] + second[:40])
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].frame_type, 0xF0)
        self.assertEqual(frames[0].sequence, 7)
        self.assertEqual(frames[0].timestamp_ms, 1000)
        self.assertEqual(frames[0].payload, b"\x00\x00\x00\x01\x65abc")

        frames = buffer.feed(second[40:])
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].frame_type, 0xFA)
        self.assertEqual(frames[0].payload, b"\xff" * 160)

    def test_rejects_impossible_length(self) -> None:
        header = bytearray(PPCS_MEDIA_HEADER_SIZE)
        header[28:32] = (PPCS_MEDIA_MAX_DATA + 1).to_bytes(4, "little")
        with self.assertRaises(ValueError):
            PpcsMediaFrameBuffer().feed(bytes(header))


class TestStreamIds(unittest.TestCase):
    def test_legacy_capability_gives_sd_and_hd(self) -> None:
        record = {"capability": json.dumps({"ver": 32, "caps": {"bps": 34}})}
        self.assertEqual(stream_ids(record), {"sd": 1, "hd": 5})

    def test_missing_capability_gives_community_default(self) -> None:
        self.assertEqual(stream_ids({}), {"sd": 1, "hd": 0})

    def test_invalid_capability_gives_community_default(self) -> None:
        record = {"capability": "{not json"}
        self.assertEqual(stream_ids(record), {"sd": 1, "hd": 0})

    def test_bps2_profiles_use_stream_base_100(self) -> None:
        bps2 = json.dumps({"0": "SD", "2": "QHD"})
        record = {"capability": json.dumps({"ver": 81, "caps": {"bps2": bps2}})}
        self.assertEqual(stream_ids(record), {"sd": 100, "hd": 102})


class TestPpcsTransportClose(unittest.TestCase):
    def test_close_sends_close_packet_three_times_only_once(self) -> None:
        peer = ("192.0.2.10", 32100)
        transport = object.__new__(PpcsTransport)
        transport.peer = peer
        transport.closed_by_peer = False
        transport._sock = mock.MagicMock()
        with mock.patch.object(transport, "_send") as send:
            transport.close()
            transport.close()
        self.assertEqual(send.call_args_list, [mock.call(PPCS_CLOSE, b"", peer)] * 3)

        transport = object.__new__(PpcsTransport)
        transport.peer = peer
        transport.closed_by_peer = True
        transport._sock = mock.MagicMock()
        with mock.patch.object(transport, "_send") as send:
            transport.close()
        send.assert_not_called()


class TestPpcsStream(unittest.TestCase):
    def test_run_raises_for_empty_record(self) -> None:
        stream = PpcsStream({}, 1, lambda frame: None)
        with mock.patch.object(stream_module, "PpcsTransport") as transport:
            with self.assertRaises(PpcsError):
                stream.run()
        transport.assert_not_called()

    def test_run_raises_when_host_key_is_missing(self) -> None:
        record = {"p2pInit": "x:y", "deviceUUID": "x"}
        stream = PpcsStream(record, 1, lambda frame: None)
        with mock.patch.object(stream_module, "PpcsTransport") as transport:
            with self.assertRaises(PpcsError):
                stream.run()
        transport.assert_not_called()

    def test_stop_before_run_returns_without_network(self) -> None:
        record = {"p2pInit": "x:y", "hostKey": "key", "deviceUUID": "x"}
        stream = PpcsStream(record, 1, lambda frame: None)
        stream.stop()
        stream.stop()
        with mock.patch.object(stream_module, "PpcsTransport") as transport:
            stream.run()
        transport.assert_not_called()

    def test_close_packet_ends_the_session_at_once(self) -> None:
        record = {"p2pInit": "x:y", "hostKey": "key", "deviceUUID": "x"}
        transport = _transport(closed=True)
        with mock.patch.object(stream_module, "PpcsTransport", return_value=transport):
            with self.assertRaisesRegex(PpcsError, "closed the session"):
                PpcsStream(record, 1, lambda frame: None).run()
        transport.poll.assert_called_once()

    def test_close_packet_after_video_ends_the_session(self) -> None:
        record = {"p2pInit": "x:y", "hostKey": "key", "deviceUUID": "x"}
        keyframe = _media_record(PPCS_MEDIA_IFRAME, 1, 0, b"\x00\x00\x00\x01\x65abc")
        transport = _transport(closed=True)
        transport.poll.return_value = [(stream_module.MEDIA_CHANNEL, keyframe)]
        frames: list[MediaFrame] = []
        with mock.patch.object(stream_module, "PpcsTransport", return_value=transport):
            with self.assertRaisesRegex(PpcsError, "closed the session"):
                PpcsStream(record, 1, frames.append).run()
        self.assertEqual([frame.kind for frame in frames], ["video"])

    def test_silent_peer_ends_the_session(self) -> None:
        record = {"p2pInit": "x:y", "hostKey": "key", "deviceUUID": "x"}
        transport = _transport(silence=stream_module.PEER_SILENCE_S + 1.0)
        with mock.patch.object(stream_module, "PpcsTransport", return_value=transport):
            with self.assertRaisesRegex(PpcsError, "stopped answering"):
                PpcsStream(record, 1, lambda frame: None).run()


if __name__ == "__main__":
    unittest.main()
