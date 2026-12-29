"""Unit tests for doorbell detection, debouncing and the push credentials."""

import base64
import json
import unittest

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from custom_components.intelbras_allo.api import _platform_access_id
from custom_components.intelbras_allo.const import PARTNER_ID
from custom_components.intelbras_allo.push import AlloPush, describe, is_ring

FAKE_USER_ID = "1001"
FAKE_EXPIRE_TIME = "1700000000000"
FAKE_INFO = {"accessid": "abc", "accesskey": "x"}


def _encrypt_signature(plaintext: str) -> str:
    """Encrypt the way the cloud signs the platform info (AES-CBC, PKCS7)."""
    seed = f"{FAKE_USER_ID}{PARTNER_ID}{FAKE_EXPIRE_TIME}"
    key = base64.b64encode(seed.encode())[:16]
    padder = padding.PKCS7(128).padder()
    data = padder.update(plaintext.encode()) + padder.finalize()
    encryptor = Cipher(algorithms.AES(key), modes.CBC(key)).encryptor()
    return base64.b64encode(encryptor.update(data) + encryptor.finalize()).decode()


class TestIsRing(unittest.TestCase):
    """Only the doorbell msgids count as a ring, wherever the cloud nests them."""

    def test_msgid_under_result(self) -> None:
        payload = json.dumps({"params": {"result": {"msgid": 111}}}).encode()
        self.assertTrue(is_ring(payload))

    def test_msgid_under_result_msg(self) -> None:
        payload = json.dumps({"params": {"result": {"msg": {"msgid": 134}}}}).encode()
        self.assertTrue(is_ring(payload))

    def test_event_without_msgid_is_not_a_ring(self) -> None:
        self.assertFalse(is_ring(json.dumps({"event": "alarm"}).encode()))

    def test_other_msgid_is_not_a_ring(self) -> None:
        payload = json.dumps({"params": {"result": {"msgid": 5}}}).encode()
        self.assertFalse(is_ring(payload))

    def test_invalid_bytes_are_not_a_ring(self) -> None:
        self.assertFalse(is_ring(b"\x80\x81 not json"))


class TestDescribe(unittest.TestCase):
    """Debug summaries carry key names, event, msgid and evt, never other values."""

    def test_only_key_names_event_msgid_and_evt_appear(self) -> None:
        inner = {"evt": "ring", "sn": "SECRET-SN", "token": "SECRET-TOKEN"}
        payload = json.dumps(
            {"event": "alarm", "params": {"result": {"msgid": 111, "msg": inner}}}
        ).encode()
        summary = describe(payload)
        for expected in ("alarm", "params", "111", "ring"):
            self.assertIn(expected, summary)
        self.assertNotIn("SECRET", summary)

    def test_undecodable_payload(self) -> None:
        self.assertEqual(describe(b"\x80\x81"), "not JSON")


class TestRingDebounce(unittest.TestCase):
    """A burst of pushes for one press notifies the listeners once."""

    def test_repeated_ring_within_window_notifies_once(self) -> None:
        push = AlloPush(None, None)
        calls: list[int] = []
        push.add_listener(lambda: calls.append(1))
        payload = json.dumps({"params": {"result": {"msgid": 111}}}).encode()
        push._handle_message(payload)
        push._handle_message(payload)
        self.assertEqual(len(calls), 1)


class TestPlatformAccessId(unittest.TestCase):
    """The broker user name is recovered from the encrypted platform signature."""

    def test_round_trip(self) -> None:
        info = base64.b64encode(json.dumps(FAKE_INFO).encode()).decode()
        signature = _encrypt_signature(info + "-tail")
        result = _platform_access_id(FAKE_USER_ID, FAKE_EXPIRE_TIME, signature)
        self.assertEqual(result, "abc")

    def test_base64_padding_may_be_stripped(self) -> None:
        info = base64.b64encode(json.dumps(FAKE_INFO).encode()).decode().rstrip("=")
        signature = _encrypt_signature(info + "-tail")
        result = _platform_access_id(FAKE_USER_ID, FAKE_EXPIRE_TIME, signature)
        self.assertEqual(result, "abc")


if __name__ == "__main__":
    unittest.main()
