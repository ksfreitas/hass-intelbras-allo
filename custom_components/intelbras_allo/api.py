"""Minimal async client for the Intelbras Allo (Meari / CloudEdge) cloud."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import random
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import quote, urlencode

import aiohttp
from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .const import (
    APP_VER,
    APP_VER_CODE,
    AUTH_ERROR_CODES,
    CA_KEY,
    CA_SECRET,
    DEFAULT_COUNTRY_CODE,
    DEFAULT_PHONE_CODE,
    LOGIN_OK_CODE,
    PARTNER_ID,
    PASSWORD_IV,
    PASSWORD_KEY,
    REDIRECT_HOST,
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


@dataclass(frozen=True)
class AlloSession:
    """Result of a successful e-mail and password login."""

    host: str
    user_id: str
    user_token: str


@dataclass(frozen=True)
class AlloPushConfig:
    """Where and how to subscribe to the live notifications."""

    host: str
    port: int
    client_id: str
    username: str
    password: str


@dataclass(frozen=True)
class AlloMessage:
    """The newest cloud message of one device.

    time is YYYYMMDDHHMMSS in the device's local time.
    """

    code: int
    time: str


@dataclass(frozen=True)
class AlloDevice:
    """The cloud's record of one doorbell.

    capabilities holds the numbers of the record's "caps" object plus "ver".
    record is the raw record, kept for the video connection. It holds the host
    key, so it is left out of repr and comparisons and must never be logged.
    """

    device_id: str
    capabilities: dict[str, int]
    record: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def supports_video(self) -> bool:
        """Live video over the PPCS peer-to-peer channel."""
        return str(self.record.get("deviceP2P") or "").lower() == "ppcs"

    def _cap(self, key: str) -> int:
        """Return one capability value; absent or negative means zero."""
        return max(self.capabilities.get(key, 0), 0)

    @property
    def supports_motion(self) -> bool:
        """Motion detection, by video (md) or by infrared sensor (pir, plv)."""
        return any(self._cap(key) for key in ("md", "pir", "plv"))

    @property
    def supports_person(self) -> bool:
        """Person detection, by human shape (pdt) or by AI type (idt)."""
        shape = self._cap("ver") >= 12 and bool(self._cap("pdt") & 1)
        return shape or bool(self._cap("idt") & 2)

    @property
    def supports_night_vision(self) -> bool:
        """Night vision mode, from capability "dnm" or its bit mask "dnm2"."""
        mode = self._cap("dnm")
        bits = self._cap("dnm2")
        if bits > 0:
            # Applied in order, so the last bit that is set wins.
            for bit, value in ((1, 1), (2, 2), (4, 3)):
                if bits & bit:
                    mode = value
        return mode == 1


def _encrypt(cipher: Cipher, data: bytes, block: int) -> str:
    pad = block - len(data) % block
    encryptor = cipher.encryptor()
    out = encryptor.update(data + bytes([pad]) * pad) + encryptor.finalize()
    return base64.b64encode(out).decode()


def encrypt_password(password: str) -> str:
    """Encrypt the password the way the app does (3DES-CBC, fixed key)."""
    cipher = Cipher(TripleDES(PASSWORD_KEY), modes.CBC(PASSWORD_IV))
    return _encrypt(cipher, password.encode(), 8)


def encrypt_account(path: str, account: str, timestamp: str) -> str:
    """Encrypt the e-mail the way the app does (AES-CBC, key derived from the path)."""
    key = base64.b64encode(f"{path}{PARTNER_ID}{timestamp}".encode())[:16]
    cipher = Cipher(algorithms.AES(key), modes.CBC(key))
    return _encrypt(cipher, account.encode(), 16)


def _platform_access_id(user_id: str, expire_time: str, signature: str) -> str:
    """Decrypt the platform signature and return the broker user name."""
    key = base64.b64encode(f"{user_id}{PARTNER_ID}{expire_time}".encode())[:16]
    decryptor = Cipher(algorithms.AES(key), modes.CBC(key)).decryptor()
    raw = decryptor.update(base64.b64decode(signature)) + decryptor.finalize()
    info = raw[: -raw[-1]].decode().split("-")[0]
    info += "=" * (-len(info) % 4)
    return str(json.loads(base64.b64decode(info))["accessid"])


def _sign(key: str, message: str) -> str:
    return base64.b64encode(
        hmac.new(key.encode(), message.encode(), hashlib.sha1).digest()
    ).decode()


def _signed_timestamp(ms: int) -> str:
    """Format an epoch in milliseconds as the cloud's signed-call timestamp.

    The app sends local time with a whole-hour offset, for example
    2026-01-02T03:04:05.006GMT-03:00.
    """
    moment = datetime.fromtimestamp(ms / 1000).astimezone()
    seconds = int((moment.utcoffset() or timedelta(0)).total_seconds())
    sign = "+" if seconds >= 0 else "-"
    hours = abs(seconds) // 3600
    return (
        f"{moment.strftime('%Y-%m-%dT%H:%M:%S')}.{moment.microsecond // 1000:03d}"
        f"GMT{sign}{hours:02d}:00"
    )


def _ca_headers(path: str, key: str, secret: str) -> dict[str, str]:
    """Build the X-Ca-* headers that sign one request path."""
    timestamp = str(int(time.time() * 1000))
    nonce = str(random.randint(100000, 999999))
    message = (
        f"api=/ppstrongs/{path}|X-Ca-Key={key}"
        f"|X-Ca-Timestamp={timestamp}|X-Ca-Nonce={nonce}"
    )
    return {
        "X-Ca-Timestamp": timestamp,
        "X-Ca-Key": key,
        "X-Ca-Nonce": nonce,
        "X-Ca-Sign": _sign(secret, message),
        "user-agent": "ha-intelbras-allo",
    }


async def _request_json(
    session: aiohttp.ClientSession, method: str, url: str, **kwargs: Any
) -> dict[str, Any]:
    try:
        async with asyncio.timeout(REQUEST_TIMEOUT):
            async with session.request(method, url, **kwargs) as resp:
                text = await resp.text()
    except (aiohttp.ClientError, asyncio.TimeoutError) as err:
        raise AlloError(f"Cloud request failed: {type(err).__name__}") from err
    try:
        parsed = json.loads(text)
    except ValueError as err:
        raise AlloError("Unexpected cloud response") from err
    if not isinstance(parsed, dict):
        raise AlloError("Unexpected cloud response")
    return parsed


async def async_login(
    session: aiohttp.ClientSession,
    email: str,
    password: str,
    country_code: str = DEFAULT_COUNTRY_CODE,
    phone_code: str = DEFAULT_PHONE_CODE,
) -> AlloSession:
    """Find the account's region and log in with e-mail and password."""
    timestamp = str(int(time.time() * 1000))
    path = "/ppstrongs/redirect"
    query = {
        "phoneType": "a",
        "sourceApp": SOURCE_APP,
        "appVer": APP_VER,
        "appVerCode": APP_VER_CODE,
        "localTime": timestamp,
        "t": timestamp,
        "lngType": "en",
        "countryCode": country_code,
        "userAccount": encrypt_account(path, email, timestamp),
        "phoneCode": phone_code,
        "partnerId": PARTNER_ID,
        "nonce": str(random.randint(10000000, 99999999)),
        "sign": hashlib.md5(
            f"GET|{path}|{timestamp}|apis.meari.com.cn".encode()
        ).hexdigest(),
    }
    redirect = await _request_json(
        session,
        "GET",
        f"https://{REDIRECT_HOST}{path}?{urlencode(query)}",
        headers=_ca_headers(path, CA_KEY, CA_SECRET),
    )
    result = redirect.get("result")
    server = result.get("apiServer") if isinstance(result, dict) else None
    if not server:
        raise AlloError(
            f"Region lookup failed (code {redirect.get('resultCode')})"
        )
    host = str(server).removeprefix("https://").strip("/")

    timestamp = str(int(time.time() * 1000))
    path = "/meari/app/login"
    body = {
        "phoneType": "a",
        "sourceApp": SOURCE_APP,
        "appVer": APP_VER,
        "iotType": "4",
        "equipmentNo": " ",
        "appVerCode": APP_VER_CODE,
        "localTime": timestamp,
        "password": encrypt_password(password),
        "t": timestamp,
        "lngType": "en",
        "countryCode": country_code,
        "userAccount": encrypt_account(path, email, timestamp),
        "encryStatus": "1",
        "phoneCode": phone_code,
    }
    parsed = await _request_json(
        session,
        "POST",
        f"https://{host}{path}",
        headers=_ca_headers(path, CA_KEY, CA_SECRET),
        data=body,
    )
    code = str(parsed.get("resultCode", ""))
    if code != LOGIN_OK_CODE:
        raise AlloAuthError(f"Login rejected (code {code})")
    result = parsed.get("result")
    if not isinstance(result, dict) or not result.get("userToken"):
        raise AlloError("Login answer has no token")
    return AlloSession(host, str(result.get("userID", "")), str(result["userToken"]))


def _find_devices(node: Any, found: dict[str, str]) -> None:
    """Collect every serial number (and name) in a device-list answer."""
    if isinstance(node, dict):
        if node.get("snNum"):
            sn = str(node["snNum"])
            found[sn] = str(node.get("deviceName") or sn)
        for value in node.values():
            _find_devices(value, found)
    elif isinstance(node, list):
        for value in node:
            _find_devices(value, found)


def _json_object(raw: Any) -> dict[str, Any]:
    """Return raw as a dict, decoding it first when it is a JSON string."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def _parse_capabilities(raw: Any) -> dict[str, int]:
    """Return the numeric capabilities of a device record, plus its "ver"."""
    outer = _json_object(raw)
    values = {
        key: value
        for key, value in _json_object(outer.get("caps")).items()
        if isinstance(value, int)
    }
    if isinstance(outer.get("ver"), int):
        values["ver"] = outer["ver"]
    return values


def _find_device(node: Any, sn: str) -> dict[str, Any] | None:
    """Return the record of the device with serial number sn, if it is listed."""
    if isinstance(node, dict):
        if node.get("deviceID") is not None and str(node.get("snNum")) == sn:
            return node
        for value in node.values():
            found = _find_device(value, sn)
            if found is not None:
                return found
    elif isinstance(node, list):
        for value in node:
            found = _find_device(value, sn)
            if found is not None:
                return found
    return None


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

    @staticmethod
    def _check_code(parsed: dict[str, Any]) -> str:
        """Raise on an auth or error result code; return the code otherwise."""
        code = str(parsed.get("resultCode", parsed.get("code", "")))
        if code in AUTH_ERROR_CODES:
            raise AlloAuthError(f"Token rejected by cloud (code {code})")
        return code

    async def _async_signed(
        self, method: str, path: str, extra: dict[str, str] | None = None
    ) -> dict[str, Any]:
        """Call an account endpoint signed with the user token."""
        _, params = self._auth()
        params.pop("userToken", None)
        params.update(extra or {})
        params["lngType"] = "en"
        params["signatureMethod"] = "HMAC-SHA1"
        params["signatureVersion"] = "1.0"
        params["signatureNonce"] = params["t"]
        params["timestamp"] = _signed_timestamp(int(params["t"]))
        params["signature"] = _sign(
            self._user_token,
            "&".join(f"{key}={params[key]}" for key in sorted(params)),
        )
        headers = _ca_headers(path, self._user_token, self._user_token)
        url = f"https://{self._host}{path}"
        if method == "GET":
            return await _request_json(
                self._session, method, f"{url}?{urlencode(params)}", headers=headers
            )
        return await _request_json(
            self._session, method, url, headers=headers, data=params
        )

    async def async_list_devices(self) -> dict[str, str]:
        """Return {serial number: name} for the devices the account can see."""
        found: dict[str, str] = {}
        calls = (
            ("GET", "/v1/app/home/list", None),
            ("POST", "/v1/app/device/info/get", {"funSwitch": "1"}),
            ("POST", "/ppstrongs/getDevice.action", None),
        )
        homes: list[str] = []
        for method, path, extra in calls:
            try:
                parsed = await self._async_signed(method, path, extra)
            except AlloError as err:
                _LOGGER.debug("Device list %s failed: %s", path, err)
                continue
            _LOGGER.debug("Device list %s: code %s", path, parsed.get("resultCode"))
            _find_devices(parsed, found)
            result = parsed.get("result")
            if isinstance(result, dict) and isinstance(result.get("homes"), list):
                homes = [
                    str(home["homeID"])
                    for home in result["homes"]
                    if isinstance(home, dict) and home.get("homeID")
                ]
        for home_id in homes:
            try:
                parsed = await self._async_signed(
                    "GET",
                    "/v1/app/home/join/device/list",
                    {"homeID": home_id, "funSwitch": "1"},
                )
            except AlloError as err:
                _LOGGER.debug("Home device list failed: %s", err)
                continue
            _find_devices(parsed, found)
        return found

    async def async_get_device(self, sn: str) -> AlloDevice | None:
        """Return the cloud record of the device with serial number sn."""
        parsed = await self._async_signed(
            "POST", "/v1/app/device/info/get", {"funSwitch": "1"}
        )
        self._check_code(parsed)
        record = _find_device(parsed, sn)
        if record is None:
            return None
        return AlloDevice(
            str(record["deviceID"]),
            _parse_capabilities(record.get("capability")),
            record=record,
        )

    async def async_get_latest_message(self, device_id: str) -> AlloMessage | None:
        """Return the newest message of one device, without consuming it."""
        parsed = await self._async_signed("GET", "/v2/app/msg/alert/latest/list")
        code = self._check_code(parsed)
        if code not in SUCCESS_CODES:
            raise AlloError(f"Message list refused (code {code})")
        devices = parsed.get("device")
        if not isinstance(devices, list):
            return None
        for item in devices:
            if not isinstance(item, dict) or str(item.get("deviceID")) != device_id:
                continue
            alert_type = item.get("imageAlertType")
            local_time = item.get("devLocalTime")
            if not isinstance(alert_type, int) or not isinstance(local_time, str):
                return None
            return AlloMessage(code=alert_type, time=local_time)
        return None

    async def async_get_push_config(self) -> AlloPushConfig:
        """Return the broker address and credentials for live notifications."""
        parsed = await self._async_signed(
            "GET", "/v2/app/config/pf/init", {"iotType": "4"}
        )
        code = self._check_code(parsed)
        if code not in SUCCESS_CODES:
            raise AlloError(f"Push configuration refused (code {code})")
        try:
            pf = parsed["result"]["pfApi"]
            platform = pf["platform"]
            return AlloPushConfig(
                host=str(pf["mqtt"]["host"]),
                port=int(pf["mqtt"]["port"]),
                client_id=self._user_id,
                username=_platform_access_id(
                    self._user_id,
                    str(platform["expireTime"]),
                    str(platform["signature"]),
                ),
                password=str(pf["mqttSignature"]),
            )
        except (IndexError, KeyError, TypeError, ValueError) as err:
            raise AlloError("Push configuration is incomplete") from err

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
