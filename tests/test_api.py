"""Unit tests for the Allo cloud client signing (no Home Assistant needed)."""

import asyncio
import base64
import hashlib
import hmac
import json
import unittest
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qsl, urlsplit

import aiohttp

# noinspection PyProtectedMember
from custom_components.intelbras_allo.api import (
    _JWT_HEADER,
    AlloError,
    MeariAlloClient,
    _find_devices,
    encrypt_account,
    encrypt_password,
)

API_MODULE = "custom_components.intelbras_allo.api"


class TestAuth(unittest.TestCase):
    """The self-signed token must be well-formed and verifiable."""

    def setUp(self) -> None:
        self.client = MeariAlloClient(
            None, "apis-us-west.cloudedge360.com", "1001", "tok-secret-123"
        )

    def test_jwt_header_constant(self) -> None:
        header = json.loads(base64.b64decode(_JWT_HEADER + "=="))
        self.assertEqual(header, {"typ": "JWT", "alg": "HS1"})

    def test_auth_signature_verifies(self) -> None:
        jwt, params = self.client._auth()
        seg1, seg2, sign = jwt.split(".")
        self.assertEqual(seg1, _JWT_HEADER)
        payload = json.loads(base64.b64decode(seg2 + "=="))
        self.assertEqual(payload["userID"], "1001")
        self.assertEqual(payload["userToken"], "tok-secret-123")
        expected = base64.b64encode(
            hmac.new(
                b"tok-secret-123", f"{seg1}.{seg2}".encode(), hashlib.sha1
            ).digest()
        ).decode()
        self.assertEqual(sign, expected)
        self.assertEqual(params["userID"], "1001")
        self.assertEqual(params["userToken"], "tok-secret-123")

    def test_auth_is_fresh_each_call(self) -> None:
        _, first = self.client._auth()
        _, second = self.client._auth()
        self.assertIn("t", first)
        self.assertGreaterEqual(int(second["t"]), int(first["t"]))


class TestSignedCalls(unittest.TestCase):
    """Signed account calls must carry the signing fields and a valid signature."""

    def setUp(self) -> None:
        self.client = MeariAlloClient(
            None, "apis-us-west.cloudedge360.com", "1001", "tok-secret-123"
        )

    def _sent_params(self, method: str, extra: dict[str, str]) -> dict[str, str]:
        """Run one signed call with HTTP mocked and return the parameters sent."""
        fake = AsyncMock(return_value={"resultCode": "1000"})
        with patch(f"{API_MODULE}._request_json", fake):
            asyncio.run(self.client._async_signed(method, "/v1/app/home/list", extra))
        args, kwargs = fake.call_args
        if method == "GET":
            return dict(parse_qsl(urlsplit(args[2]).query))
        return dict(kwargs["data"])

    def test_signed_call_has_signing_fields(self) -> None:
        sent = self._sent_params("POST", {"homeID": "home-1", "funSwitch": "1"})
        self.assertEqual(sent["homeID"], "home-1")
        self.assertEqual(sent["lngType"], "en")
        self.assertEqual(sent["signatureMethod"], "HMAC-SHA1")
        self.assertEqual(sent["signatureVersion"], "1.0")
        self.assertEqual(sent["signatureNonce"], sent["t"])
        self.assertRegex(
            sent["timestamp"],
            r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}GMT[+-]\d{2}:00$",
        )
        # The timestamp must be the local clock time of t, with t's milliseconds.
        moment = datetime.fromtimestamp(int(sent["t"]) / 1000)
        self.assertEqual(
            sent["timestamp"][:23],
            f"{moment:%Y-%m-%dT%H:%M:%S}.{int(sent['t']) % 1000:03d}",
        )

    def test_signed_get_carries_the_same_fields(self) -> None:
        sent = self._sent_params("GET", {"homeID": "home-1"})
        self.assertEqual(sent["signatureNonce"], sent["t"])
        self.assertEqual(sent["lngType"], "en")
        self.assertIn("signature", sent)

    def test_signature_is_hmac_over_sorted_params(self) -> None:
        sent = self._sent_params("POST", {"homeID": "home-1", "funSwitch": "1"})
        signature = sent.pop("signature")
        message = "&".join(f"{key}={sent[key]}" for key in sorted(sent))
        expected = base64.b64encode(
            hmac.new(b"tok-secret-123", message.encode(), hashlib.sha1).digest()
        ).decode()
        self.assertEqual(signature, expected)


class TestLoginHelpers(unittest.TestCase):
    """The app's password and account encryption, and device-list parsing."""

    def test_password_is_3des_cbc(self) -> None:
        self.assertEqual(encrypt_password("test1234"), "o4J/DTsdUP5rxwe5zVCwZg==")

    def test_account_key_depends_only_on_path(self) -> None:
        first = encrypt_account("/meari/app/login", "a@example.com", "1")
        second = encrypt_account("/meari/app/login", "a@example.com", "2")
        self.assertEqual(first, second)

    def test_find_devices_walks_nested_answers(self) -> None:
        found: dict[str, str] = {}
        _find_devices(
            {"result": {"doorbell": [{"snNum": "sn1", "deviceName": "Gate"}], "x": [{"snNum": "sn2"}]}},
            found,
        )
        self.assertEqual(found, {"sn1": "Gate", "sn2": "sn2"})


class TestCloudErrors(unittest.IsolatedAsyncioTestCase):
    """Cloud errors must not echo the session token or the response body."""

    def setUp(self) -> None:
        self.token = "test-token"

    def _client(self, session: MagicMock) -> MeariAlloClient:
        """Return a client that sends its requests through the given session."""
        return MeariAlloClient(
            session, "apis-us-west.cloudedge360.com", "1001", self.token
        )

    def _failing_session(self) -> MagicMock:
        """Return a session whose requests fail with an error naming the token."""
        error = aiohttp.ClientError(f"connection reset while sending {self.token}")
        session = MagicMock()
        session.get.side_effect = error
        session.post.side_effect = error
        return session

    @staticmethod
    def _answering_session(body: str) -> MagicMock:
        """Return a session whose requests answer with the given body text."""
        response = MagicMock()
        response.text = AsyncMock(return_value=body)
        session = MagicMock()
        session.get.return_value.__aenter__.return_value = response
        session.post.return_value.__aenter__.return_value = response
        return session

    async def test_shadow_request_error_hides_token(self) -> None:
        client = self._client(self._failing_session())
        with self.assertRaises(AlloError) as ctx:
            await client.async_get_shadow("SN1")
        self.assertNotIn(self.token, str(ctx.exception))

    async def test_set_dp_request_error_hides_token(self) -> None:
        client = self._client(self._failing_session())
        with self.assertRaises(AlloError) as ctx:
            await client.async_set_dp("SN1", {"101": 1})
        self.assertNotIn(self.token, str(ctx.exception))

    async def test_shadow_non_json_hides_response_text(self) -> None:
        body = f"<html>gateway error for {self.token}</html>"
        client = self._client(self._answering_session(body))
        with self.assertRaises(AlloError) as ctx:
            await client.async_get_shadow("SN1")
        self.assertNotIn(self.token, str(ctx.exception))

    async def test_set_dp_non_json_hides_response_text(self) -> None:
        body = f"<html>gateway error for {self.token}</html>"
        client = self._client(self._answering_session(body))
        with self.assertRaises(AlloError) as ctx:
            await client.async_set_dp("SN1", {"101": 1})
        self.assertNotIn(self.token, str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
