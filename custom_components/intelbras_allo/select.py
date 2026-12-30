"""Select entities for Intelbras Allo."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AlloConfigEntry
from .api import AlloError
from .const import DP_NIGHT_VISION
from .coordinator import AlloCoordinator
from .entity import AlloEntity

# Night vision option and the integer written to DP_NIGHT_VISION for it.
NIGHT_VISION_VALUES: dict[str, int] = {"auto": 0, "day": 1, "night": 2}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlloConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the night vision select, once the doorbell's capabilities are known."""
    coordinator = entry.runtime_data
    pending = True

    @callback
    def add_supported_selects() -> None:
        """Add the night vision select once the doorbell supports it."""
        nonlocal pending
        device = coordinator.device
        if not pending or device is None:
            return
        pending = False
        if device.supports_night_vision:
            async_add_entities([AlloNightVision(coordinator)])

    add_supported_selects()
    entry.async_on_unload(coordinator.async_add_listener(add_supported_selects))


class AlloNightVision(AlloEntity, SelectEntity):
    """Night vision mode: automatic, day (colour) or night (black and white)."""

    _attr_translation_key = "night_vision"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = list(NIGHT_VISION_VALUES)

    def __init__(self, coordinator: AlloCoordinator) -> None:
        super().__init__(coordinator, "night_vision")

    @property
    def current_option(self) -> str | None:
        data = self.coordinator.data or {}
        raw = data.get(DP_NIGHT_VISION)
        if raw is None:
            return None
        for option, value in NIGHT_VISION_VALUES.items():
            if str(raw) == str(value):
                return option
        return None

    async def async_select_option(self, option: str) -> None:
        """Write the chosen night vision mode to the doorbell."""
        try:
            await self.coordinator.client.async_set_dp(
                self.coordinator.sn, {DP_NIGHT_VISION: NIGHT_VISION_VALUES[option]}
            )
        except AlloError as err:
            raise HomeAssistantError(
                f"Could not set the night vision mode: {err}"
            ) from err
        await self.coordinator.async_request_refresh()
