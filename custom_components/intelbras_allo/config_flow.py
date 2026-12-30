"""Config flow for Intelbras Allo."""

from __future__ import annotations

from collections.abc import Mapping
import logging
import re
import secrets
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    AlloAuthError,
    AlloError,
    AlloSession,
    MeariAlloClient,
    async_login,
)
from .const import (
    CONF_API_HOST,
    CONF_CAMERA_AUDIO,
    CONF_CAMERA_QUALITY,
    CONF_COUNTRY_CODE,
    CONF_EMAIL_ADDRESS,
    CONF_PHONE_CODE,
    CONF_RTSP_EXPOSE,
    CONF_RTSP_PASSWORD,
    CONF_RTSP_PORT,
    CONF_RTSP_USERNAME,
    CONF_SN,
    CONF_USER_ID,
    CONF_USER_TOKEN,
    DEFAULT_API_HOST,
    DEFAULT_CAMERA_AUDIO,
    DEFAULT_CAMERA_QUALITY,
    DEFAULT_COUNTRY_CODE,
    DEFAULT_NAME,
    DEFAULT_PHONE_CODE,
    DEFAULT_RTSP_EXPOSE,
    DEFAULT_RTSP_PORT,
    DEFAULT_RTSP_USERNAME,
    DOMAIN,
    RTSP_PORT_MAX,
    RTSP_PORT_MIN,
    RTSP_URL_HINT,
    VIDEO_QUALITIES,
)

_LOGGER = logging.getLogger(__name__)

CONF_PASSWORD_FIELD = "password"

# Menu entries; each one is also the id of the step that it opens.
MENU_OPTIONS = ["password", "token"]

# The session token is sent to the server, so only cloud names are accepted.
API_HOST_SUFFIX = ".cloudedge360.com"
HOST_PATTERN = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)*")

PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
EMAIL_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.EMAIL))

STEP_PASSWORD_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL_ADDRESS): EMAIL_SELECTOR,
        vol.Required(CONF_PASSWORD_FIELD): PASSWORD_SELECTOR,
        vol.Required(CONF_COUNTRY_CODE, default=DEFAULT_COUNTRY_CODE): str,
        vol.Required(CONF_PHONE_CODE, default=DEFAULT_PHONE_CODE): str,
    }
)

STEP_TOKEN_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USER_ID): str,
        vol.Required(CONF_USER_TOKEN): PASSWORD_SELECTOR,
        vol.Required(CONF_API_HOST, default=DEFAULT_API_HOST): str,
    }
)


def _suggest(values: Mapping[str, Any], *keys: str) -> dict[str, Any]:
    """Pick the values that may prefill a form. Secrets are never listed."""
    return {key: values[key] for key in keys if key in values}


def _normalize_host(value: str) -> str:
    return value.strip().lower().removeprefix("https://").strip("/")


def _is_allowed_host(host: str, saved: str | None) -> bool:
    """Accept a cloud server name, or the one that the entry already uses."""
    if saved and host == saved:
        return True
    return host.endswith(API_HOST_SUFFIX) and HOST_PATTERN.fullmatch(host) is not None


def _is_header_value(value: str) -> bool:
    """Tell whether a typed value is non-empty printable ASCII without spaces."""
    return bool(value) and value.isascii() and value.isprintable() and " " not in value


class AlloConfigFlow(ConfigFlow, domain=DOMAIN):
    """Get a cloud session for one doorbell, by password or by session token.

    The same steps add an entry, reconfigure it and sign it in again. The
    password is used only to obtain the account token and is not stored.
    """

    VERSION = 1

    def __init__(self) -> None:
        self._account: dict[str, str] = {}
        self._session: AlloSession | None = None
        self._devices: dict[str, str] = {}

    def _client(self) -> MeariAlloClient:
        assert self._session is not None
        return MeariAlloClient(
            async_get_clientsession(self.hass),
            self._session.host,
            self._session.user_id,
            self._session.user_token,
        )

    def _entry_to_update(self) -> ConfigEntry | None:
        """Return the entry being reconfigured or signed in again, if any."""
        if self.source == SOURCE_REAUTH:
            return self._get_reauth_entry()
        if self.source == SOURCE_RECONFIGURE:
            return self._get_reconfigure_entry()
        return None

    async def _async_try_login(
        self, account: dict[str, str], password: str
    ) -> str | None:
        """Log in. Return an error key, or None on success."""
        try:
            self._session = await async_login(
                async_get_clientsession(self.hass),
                account[CONF_EMAIL_ADDRESS],
                password,
                account[CONF_COUNTRY_CODE],
                account[CONF_PHONE_CODE],
            )
        except AlloAuthError as err:
            _LOGGER.warning("Allo login failed: %s", err)
            return "invalid_auth"
        except AlloError as err:
            _LOGGER.warning("Allo login failed: %s", err)
            return "cannot_connect"
        except Exception:  # noqa: BLE001 - surface anything unexpected to the user
            _LOGGER.exception("Unexpected error during the Allo login")
            return "unknown"
        return None

    async def _async_check_token(self) -> str | None:
        """Probe a typed token. Return an error key, or None when it is accepted.

        The device list hides rejections, so it cannot be used for this.
        """
        try:
            await self._client().async_get_push_config()
        except AlloAuthError as err:
            _LOGGER.warning("Allo token rejected: %s", err)
            return "invalid_token"
        except AlloError as err:
            _LOGGER.warning("Could not check the Allo token: %s", err)
            return "cannot_connect"
        return None

    async def _async_create(self, sn: str) -> ConfigFlowResult | None:
        """Validate the device and create the entry, or return None."""
        assert self._session is not None
        await self.async_set_unique_id(sn)
        self._abort_if_unique_id_configured()
        try:
            await self._client().async_get_shadow(sn)
        except AlloError as err:
            _LOGGER.warning("Could not read the Allo device: %s", err)
            return None
        return self.async_create_entry(
            title=self._devices.get(sn) or DEFAULT_NAME,
            data={
                **self._account,
                CONF_API_HOST: self._session.host,
                CONF_USER_ID: self._session.user_id,
                CONF_USER_TOKEN: self._session.user_token,
                CONF_SN: sn,
            },
        )

    async def _async_discover(self) -> ConfigFlowResult:
        """Add the only device of the account, or ask which one."""
        self._devices = await self._client().async_list_devices()
        if len(self._devices) == 1:
            result = await self._async_create(next(iter(self._devices)))
            if result is not None:
                return result
        if len(self._devices) > 1:
            return await self.async_step_device()
        return await self.async_step_serial()

    async def _async_update_entry(
        self, entry: ConfigEntry, rejected: str
    ) -> ConfigFlowResult | str:
        """Save the new session if it can read the doorbell of the entry.

        Return the abort result, or an error key to show on the form.
        """
        assert self._session is not None
        sn = entry.data[CONF_SN]
        client = self._client()
        devices = await client.async_list_devices()
        if devices and sn not in devices:
            return "wrong_account"
        try:
            await client.async_get_shadow(sn)
        except AlloAuthError as err:
            _LOGGER.warning("Allo session rejected: %s", err)
            return rejected
        except AlloError as err:
            _LOGGER.warning("Could not read the Allo device: %s", err)
            return "cannot_read_device"
        # Replace all the data: a token session must drop the old account keys.
        return self.async_update_reload_and_abort(
            entry,
            data={
                **self._account,
                CONF_API_HOST: self._session.host,
                CONF_USER_ID: self._session.user_id,
                CONF_USER_TOKEN: self._session.user_token,
                CONF_SN: sn,
            },
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask how to sign in."""
        return self.async_show_menu(step_id="user", menu_options=MENU_OPTIONS)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Replace the session of an entry, asking how to sign in."""
        return self.async_show_menu(step_id="reconfigure", menu_options=MENU_OPTIONS)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """The cloud rejected the token: sign in again."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask how to sign in again."""
        return self.async_show_menu(step_id="reauth_confirm", menu_options=MENU_OPTIONS)

    async def async_step_password(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Sign in with the e-mail and password of the Allo account."""
        errors: dict[str, str] = {}
        entry = self._entry_to_update()
        if user_input is not None:
            account = {
                CONF_EMAIL_ADDRESS: user_input[CONF_EMAIL_ADDRESS].strip(),
                CONF_COUNTRY_CODE: user_input[CONF_COUNTRY_CODE].strip().upper(),
                CONF_PHONE_CODE: user_input[CONF_PHONE_CODE].strip().lstrip("+"),
            }
            error = await self._async_try_login(
                account, user_input[CONF_PASSWORD_FIELD]
            )
            if error is None:
                self._account = account
                if entry is None:
                    return await self._async_discover()
                result = await self._async_update_entry(entry, "invalid_auth")
                if not isinstance(result, str):
                    return result
                error = result
            errors["base"] = error
        current = user_input or (entry.data if entry else {})
        return self.async_show_form(
            step_id="password",
            data_schema=self.add_suggested_values_to_schema(
                STEP_PASSWORD_SCHEMA,
                _suggest(
                    current, CONF_EMAIL_ADDRESS, CONF_COUNTRY_CODE, CONF_PHONE_CODE
                ),
            ),
            errors=errors,
        )

    async def async_step_token(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Use an existing session: user ID, session token and server."""
        errors: dict[str, str] = {}
        entry = self._entry_to_update()
        if user_input is not None:
            user_id = user_input[CONF_USER_ID].strip()
            token = user_input[CONF_USER_TOKEN].strip()
            host = _normalize_host(user_input[CONF_API_HOST])
            saved = entry.data.get(CONF_API_HOST) if entry else None
            error: str | None
            if not (_is_header_value(user_id) and _is_header_value(token)):
                error = "invalid_token"
            elif not _is_allowed_host(host, saved):
                error = "invalid_host"
            else:
                self._session = AlloSession(host, user_id, token)
                self._account = {}
                error = await self._async_check_token()
                if error is None:
                    if entry is None:
                        return await self._async_discover()
                    result = await self._async_update_entry(entry, "invalid_token")
                    if not isinstance(result, str):
                        return result
                    error = result
            errors["base"] = error
        current = user_input or (entry.data if entry else {})
        return self.async_show_form(
            step_id="token",
            data_schema=self.add_suggested_values_to_schema(
                STEP_TOKEN_SCHEMA, _suggest(current, CONF_USER_ID, CONF_API_HOST)
            ),
            errors=errors,
        )

    async def async_step_device(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick one of several devices."""
        errors: dict[str, str] = {}
        if user_input is not None:
            result = await self._async_create(user_input[CONF_SN])
            if result is not None:
                return result
            errors["base"] = "cannot_read_device"
        return self.async_show_form(
            step_id="device",
            data_schema=vol.Schema({vol.Required(CONF_SN): vol.In(self._devices)}),
            errors=errors,
        )

    async def async_step_serial(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the serial number when the account lists no device."""
        errors: dict[str, str] = {}
        if user_input is not None:
            result = await self._async_create(user_input[CONF_SN].strip())
            if result is not None:
                return result
            errors["base"] = "cannot_read_device"
        return self.async_show_form(
            step_id="serial",
            data_schema=vol.Schema({vol.Required(CONF_SN): str}),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow that serves the live video over RTSP."""
        return AlloOptionsFlow()


RTSP_PORT_SELECTOR = NumberSelector(
    NumberSelectorConfig(
        min=RTSP_PORT_MIN,
        max=RTSP_PORT_MAX,
        step=1,
        mode=NumberSelectorMode.BOX,
    )
)


def _video_schema(current: Mapping[str, Any]) -> vol.Schema:
    """Build the video form from the saved or entered values.

    The camera quality is the stream that the Home Assistant camera shows.
    A password that is not saved yet gets a new random default.
    """
    password = current.get(CONF_RTSP_PASSWORD) or secrets.token_urlsafe(12)
    return vol.Schema(
        {
            vol.Required(
                CONF_CAMERA_QUALITY,
                default=current.get(CONF_CAMERA_QUALITY, DEFAULT_CAMERA_QUALITY),
            ): SelectSelector(
                SelectSelectorConfig(
                    options=list(VIDEO_QUALITIES),
                    translation_key=CONF_CAMERA_QUALITY,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(
                CONF_CAMERA_AUDIO,
                default=bool(current.get(CONF_CAMERA_AUDIO, DEFAULT_CAMERA_AUDIO)),
            ): BooleanSelector(),
            vol.Required(
                CONF_RTSP_EXPOSE,
                default=bool(current.get(CONF_RTSP_EXPOSE, DEFAULT_RTSP_EXPOSE)),
            ): BooleanSelector(),
            vol.Required(
                CONF_RTSP_PORT,
                default=int(current.get(CONF_RTSP_PORT, DEFAULT_RTSP_PORT)),
            ): RTSP_PORT_SELECTOR,
            vol.Required(
                CONF_RTSP_USERNAME,
                default=str(current.get(CONF_RTSP_USERNAME, DEFAULT_RTSP_USERNAME)),
            ): str,
            vol.Required(CONF_RTSP_PASSWORD, default=str(password)): PASSWORD_SELECTOR,
        }
    )


class AlloOptionsFlow(OptionsFlowWithReload):
    """Pick the camera quality and serve the live video over RTSP, with credentials.

    The config entry reloads when the options are saved.
    """

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the camera quality, then whether and how to serve the live video."""
        errors: dict[str, str] = {}
        if user_input is not None:
            expose = bool(user_input[CONF_RTSP_EXPOSE])
            username = str(user_input[CONF_RTSP_USERNAME]).strip()
            password = str(user_input[CONF_RTSP_PASSWORD])
            if expose and not (username and password):
                errors["base"] = "empty_credentials"
            else:
                return self.async_create_entry(
                    data={
                        CONF_CAMERA_QUALITY: user_input[CONF_CAMERA_QUALITY],
                        CONF_CAMERA_AUDIO: bool(user_input[CONF_CAMERA_AUDIO]),
                        CONF_RTSP_EXPOSE: expose,
                        CONF_RTSP_PORT: int(user_input[CONF_RTSP_PORT]),
                        CONF_RTSP_USERNAME: username,
                        CONF_RTSP_PASSWORD: password,
                    }
                )
        current: Mapping[str, Any] = (
            self.config_entry.options if user_input is None else user_input
        )
        return self.async_show_form(
            step_id="init",
            data_schema=_video_schema(current),
            description_placeholders={"url": RTSP_URL_HINT},
            errors=errors,
        )
