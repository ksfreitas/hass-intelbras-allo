"""Minimal async client for the Intelbras Allo (Meari / CloudEdge) cloud."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import time
from typing import Any
from urllib.parse import quote, urlencode

import aiohttp

from .const import (
    APP_VER,
    APP_VER_CODE,
    AUTH_ERROR_CODES,
    REQUEST_TIMEOUT,
    SOURCE_APP,
    SUCCESS_CODES,
)

_LOGGER = logging.getLogger(__name__)

_JWT_HEADER = base64.b64encode(
    json.dumps({"typ": "JWT", "alg": "HS1"}, separators=(",", ":")).encode()
).decode()


class AlloError(Exception):
    """A cloud request failed."""


class AlloAuthError(AlloError):
    """The user id or token was rejected by the cloud."""


class MeariAlloClient:
    """Talks to the Allo cloud with the account's long-lived token.

    Authentication is a self-signed token (the cloud's "jwt" header): the
    account token is both a claim and the HMAC-SHA1 key, so no password is
    exchanged on each call. The same token is accepted on every endpoint used
    here, which is why one header serves both the state reads and the gate
    command.
    """

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        user_id: str,
        user_token: str,
    ) -> None:
        self._session = session
        self._host = host
        self._user_id = user_id
        self._user_token = user_token

    @property
    def host(self) -> str:
        """Return the cloud host this client talks to."""
        return self._host

    def _auth(self) -> tuple[str, dict[str, str]]:
        """Build the signed token and the matching base parameters."""
        payload = {
            "userID": self._user_id,
            "userToken": self._user_token,
            "phoneCode": "55",
            "countryCode": "BR",
            "phoneType": "a",
            "t": str(int(time.time() * 1000)),
            "appVer": APP_VER,
            "appVerCode": APP_VER_CODE,
            "lngType": "br",
            "sourceApp": SOURCE_APP,
        }
        seg2 = base64.b64encode(
            json.dumps(payload, separators=(",", ":")).encode()
        ).decode()
        message = f"{_JWT_HEADER}.{seg2}"
        sign = base64.b64encode(
            hmac.new(self._user_token.encode(), message.encode(), hashlib.sha1).digest()
        ).decode()
        return f"{message}.{sign}", payload

    def _check_code(self, parsed: dict[str, Any]) -> str:
        """Raise on an auth or error result code; return the code otherwise."""
        code = str(parsed.get("resultCode", parsed.get("code", "")))
        if code in AUTH_ERROR_CODES:
            raise AlloAuthError(f"Token rejected by cloud (code {code})")
        return code

    async def async_get_shadow(self, sn: str) -> dict[str, Any]:
        """Return the device shadow as a map of DP code (str) to value."""
        jwt, params = self._auth()
        query = dict(params)
        query["sn"] = sn
        url = f"https://{self._host}/meari/app/iot/model/get?{urlencode(query)}"
        headers = {"jwt": jwt, "phonetype": "a", "user-agent": "ha-intelbras-allo"}
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT):
                async with self._session.get(url, headers=headers) as resp:
                    text = await resp.text()
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise AlloError(f"Cloud request failed: {err}") from err
        try:
            parsed = json.loads(text)
        except ValueError as err:
            raise AlloError(f"Unexpected cloud response: {text[:120]}") from err
        code = self._check_code(parsed)
        result = parsed.get("result")
        if not isinstance(result, dict):
            raise AlloError(f"Cloud returned no device state (code {code})")
        return {str(key): value for key, value in result.items()}

    async def async_set_dp(self, sn: str, values: dict[str, Any]) -> None:
        """Write one or more DP values to the device shadow."""
        jwt, params = self._auth()
        shadow = json.dumps(values, separators=(",", ":"))
        # The shadow JSON is the empty-named form field, before the base params.
        body = "=" + quote(shadow) + "&" + urlencode(params)
        url = f"https://{self._host}/meari/app/iot/model/set?sn={sn}"
        headers = {
            "jwt": jwt,
            "phonetype": "a",
            "user-agent": "ha-intelbras-allo",
            "content-type": "application/x-www-form-urlencoded",
        }
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT):
                async with self._session.post(url, headers=headers, data=body) as resp:
                    text = await resp.text()
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise AlloError(f"Cloud request failed: {err}") from err
        try:
            parsed = json.loads(text)
        except ValueError as err:
            raise AlloError(f"Unexpected cloud response: {text[:120]}") from err
        code = self._check_code(parsed)
        if code not in SUCCESS_CODES:
            raise AlloError(f"Cloud rejected the command (code {code})")
