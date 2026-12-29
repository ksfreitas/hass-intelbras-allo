"""Data update coordinator for Intelbras Allo."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import AlloAuthError, AlloError, MeariAlloClient
from .const import DOMAIN, SCAN_INTERVAL
from .push import AlloPush

_LOGGER = logging.getLogger(__name__)


class AlloCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Polls one device's shadow on a fixed interval."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: MeariAlloClient,
        sn: str,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{sn}",
            update_interval=SCAN_INTERVAL,
            config_entry=entry,
        )
        self.client = client
        self.sn = sn
        self.push = AlloPush(hass, client)

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            return await self.client.async_get_shadow(self.sn)
        except AlloAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except AlloError as err:
            raise UpdateFailed(str(err)) from err
