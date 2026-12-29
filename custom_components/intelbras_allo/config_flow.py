"""Config flow for Intelbras Allo."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_NAME
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import AlloAuthError, AlloError, MeariAlloClient
from .const import (
    CONF_API_HOST,
    CONF_SN,
    CONF_USER_ID,
    CONF_USER_TOKEN,
    DEFAULT_API_HOST,
    DEFAULT_NAME,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_NAME, default=DEFAULT_NAME): str,
        vol.Required(CONF_SN): str,
        vol.Required(CONF_USER_ID): str,
        vol.Required(CONF_USER_TOKEN): str,
        vol.Required(CONF_API_HOST, default=DEFAULT_API_HOST): str,
    }
)


class AlloConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add one Allo device by its cloud credentials and serial number."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Collect credentials, validate against the cloud, create the entry."""
        errors: dict[str, str] = {}
        if user_input is not None:
            sn = user_input[CONF_SN].strip()
            await self.async_set_unique_id(sn)
            self._abort_if_unique_id_configured()
            client = MeariAlloClient(
                async_get_clientsession(self.hass),
                user_input[CONF_API_HOST].strip(),
                user_input[CONF_USER_ID].strip(),
                user_input[CONF_USER_TOKEN].strip(),
            )
            try:
                await client.async_get_shadow(sn)
            except AlloAuthError:
                errors["base"] = "invalid_auth"
            except AlloError:
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001 - surface anything unexpected to the user
                _LOGGER.exception("Unexpected error validating the Allo device")
                errors["base"] = "unknown"
            else:
                return self.async_create_entry(
                    title=user_input[CONF_NAME].strip() or DEFAULT_NAME,
                    data={
                        CONF_API_HOST: user_input[CONF_API_HOST].strip(),
                        CONF_USER_ID: user_input[CONF_USER_ID].strip(),
                        CONF_USER_TOKEN: user_input[CONF_USER_TOKEN].strip(),
                        CONF_SN: sn,
                    },
                )
        return self.async_show_form(
            step_id="user", data_schema=STEP_USER_SCHEMA, errors=errors
        )
