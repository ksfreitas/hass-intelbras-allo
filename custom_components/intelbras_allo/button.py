"""Gate and reboot buttons for Intelbras Allo."""

from __future__ import annotations

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AlloConfigEntry
from .api import AlloError
from .const import DP_REBOOT, DP_RELAY_TRIGGER
from .coordinator import AlloCoordinator
from .entity import AlloEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlloConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the gate and reboot buttons."""
    coordinator = entry.runtime_data
    async_add_entities([AlloGateButton(coordinator), AlloRebootButton(coordinator)])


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


class AlloRebootButton(AlloEntity, ButtonEntity):
    """Reboots the doorbell."""

    _attr_translation_key = "reboot"
    _attr_device_class = ButtonDeviceClass.RESTART
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: AlloCoordinator) -> None:
        super().__init__(coordinator, "reboot")

    async def async_press(self) -> None:
        """Send the reboot command."""
        try:
            await self.coordinator.client.async_set_dp(
                self.coordinator.sn, {DP_REBOOT: "1"}
            )
        except AlloError as err:
            raise HomeAssistantError(f"Could not reboot the doorbell: {err}") from err
