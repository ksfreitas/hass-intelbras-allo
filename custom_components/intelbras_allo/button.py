"""Gate button for Intelbras Allo."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AlloConfigEntry
from .api import AlloError
from .const import DP_RELAY_TRIGGER
from .coordinator import AlloCoordinator
from .entity import AlloEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlloConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the gate button."""
    async_add_entities([AlloGateButton(entry.runtime_data)])


class AlloGateButton(AlloEntity, ButtonEntity):
    """Pulses the device relay to open the gate."""

    _attr_translation_key = "gate"
    _attr_icon = "mdi:gate"

    def __init__(self, coordinator: AlloCoordinator) -> None:
        super().__init__(coordinator, "gate")

    async def async_press(self) -> None:
        """Send the open-gate command."""
        try:
            await self.coordinator.client.async_set_dp(
                self.coordinator.sn, {DP_RELAY_TRIGGER: 1}
            )
        except AlloError as err:
            raise HomeAssistantError(f"Could not open the gate: {err}") from err
