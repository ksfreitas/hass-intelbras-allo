"""The Intelbras Allo integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import MeariAlloClient
from .const import CONF_API_HOST, CONF_SN, CONF_USER_ID, CONF_USER_TOKEN, DOMAIN
from .coordinator import AlloCoordinator

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.EVENT,
    Platform.SENSOR,
]

type AlloConfigEntry = ConfigEntry[AlloCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: AlloConfigEntry) -> bool:
    """Set up Intelbras Allo from a config entry."""
    client = MeariAlloClient(
        async_get_clientsession(hass),
        entry.data[CONF_API_HOST],
        entry.data[CONF_USER_ID],
        entry.data[CONF_USER_TOKEN],
    )
    allo_coordinator = AlloCoordinator(hass, entry, client, entry.data[CONF_SN])
    await allo_coordinator.async_config_entry_first_refresh()
    entry.runtime_data = allo_coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(
        hass, allo_coordinator.push.async_run(), f"{DOMAIN}_push"
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AlloConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
