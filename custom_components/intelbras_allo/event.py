"""Doorbell event entity for Intelbras Allo."""

from __future__ import annotations

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AlloConfigEntry
from .coordinator import AlloCoordinator
from .entity import AlloEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlloConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the doorbell event entity."""
    async_add_entities([AlloDoorbell(entry.runtime_data)])


class AlloDoorbell(AlloEntity, EventEntity):
    """Fires a ring event when someone presses the doorbell."""

    _attr_translation_key = "doorbell"
    _attr_device_class = EventDeviceClass.DOORBELL
    _attr_event_types = ["ring"]

    def __init__(self, coordinator: AlloCoordinator) -> None:
        super().__init__(coordinator, "doorbell")

    async def async_added_to_hass(self) -> None:
        """Listen for push notifications while the entity is enabled."""
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.push.add_listener(self._handle_ring))

    @callback
    def _handle_ring(self) -> None:
        """Record a ring event and write the new state."""
        self._trigger_event("ring")
        self.async_write_ha_state()
