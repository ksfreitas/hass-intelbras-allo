"""Binary sensors for Intelbras Allo."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AlloConfigEntry
from .const import DP_RELAY_ENABLE
from .coordinator import AlloCoordinator
from .entity import AlloEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlloConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Allo binary sensors."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            AlloConnectivity(coordinator),
            AlloRelayEnabled(coordinator),
        ]
    )


class AlloConnectivity(AlloEntity, BinarySensorEntity):
    """On while the last cloud poll succeeded."""

    _attr_translation_key = "connectivity"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: AlloCoordinator) -> None:
        super().__init__(coordinator, "connectivity")

    @property
    def available(self) -> bool:
        """Always available, so it can report a lost connection."""
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.last_update_success


class AlloRelayEnabled(AlloEntity, BinarySensorEntity):
    """Whether the gate relay feature is enabled on the device."""

    _attr_translation_key = "relay_enabled"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: AlloCoordinator) -> None:
        super().__init__(coordinator, "relay_enabled")

    @property
    def is_on(self) -> bool | None:
        data = self.coordinator.data or {}
        raw = data.get(DP_RELAY_ENABLE)
        if raw is None:
            return None
        return str(raw) == "1"
