"""Config flow for Intelbras Allo."""

from __future__ import annotations

from collections.abc import Mapping
import logging
import secrets
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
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

PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
EMAIL_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.EMAIL))

STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL_ADDRESS): EMAIL_SELECTOR,
        vol.Required(CONF_PASSWORD_FIELD): PASSWORD_SELECTOR,
        vol.Required(CONF_COUNTRY_CODE, default=DEFAULT_COUNTRY_CODE): str,
        vol.Required(CONF_PHONE_CODE, default=DEFAULT_PHONE_CODE): str,
    }
)


class AlloConfigFlow(ConfigFlow, domain=DOMAIN):
    """Log in with the Allo account and add one device.

    The password is used only to obtain the account token and is not stored.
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

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the Allo account and find its devices."""
        errors: dict[str, str] = {}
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
                self._devices = await self._client().async_list_devices()
                if len(self._devices) == 1:
                    result = await self._async_create(next(iter(self._devices)))
                    if result is not None:
                        return result
                if len(self._devices) > 1:
                    return await self.async_step_device()
                return await self.async_step_serial()
            errors["base"] = error
        return self.async_show_form(
            step_id="user", data_schema=STEP_USER_SCHEMA, errors=errors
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

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """The cloud rejected the token: ask for the password again."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            error = await self._async_try_login(
                dict(entry.data), user_input[CONF_PASSWORD_FIELD]
            )
            if error is None:
                assert self._session is not None
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        CONF_API_HOST: self._session.host,
                        CONF_USER_ID: self._session.user_id,
                        CONF_USER_TOKEN: self._session.user_token,
                    },
                )
            errors["base"] = error
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {vol.Required(CONF_PASSWORD_FIELD): PASSWORD_SELECTOR}
            ),
            description_placeholders={"email": entry.data[CONF_EMAIL_ADDRESS]},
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
