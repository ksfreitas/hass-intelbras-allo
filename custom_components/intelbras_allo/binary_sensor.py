"""Binary sensors for Intelbras Allo."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later

from . import AlloConfigEntry
from .const import DP_RELAY_ENABLE, MOTION_HOLD_SECONDS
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
    pending = True

    @callback
    def add_supported_detections() -> None:
        """Add the detection sensors once the doorbell's capabilities are known."""
        nonlocal pending
        device = coordinator.device
        if not pending or device is None:
            return
        pending = False
        detections: list[AlloDetection] = []
        if device.supports_motion:
            detections.append(
                AlloDetection(
                    coordinator,
                    "motion",
                    BinarySensorDeviceClass.MOTION,
                    frozenset({"motion", "person"}),
                )
            )
        if device.supports_person:
            detections.append(
                AlloDetection(
                    coordinator,
                    "person",
                    BinarySensorDeviceClass.OCCUPANCY,
                    frozenset({"person"}),
                )
            )
        async_add_entities(detections)

    add_supported_detections()
    entry.async_on_unload(coordinator.async_add_listener(add_supported_detections))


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


class AlloDetection(AlloEntity, BinarySensorEntity):
    """On for a while after the cloud reports one of the given message kinds."""

    def __init__(
        self,
        coordinator: AlloCoordinator,
        key: str,
        device_class: BinarySensorDeviceClass,
        kinds: frozenset[str],
    ) -> None:
        super().__init__(coordinator, key)
        self._attr_translation_key = key
        self._attr_device_class = device_class
        self._attr_is_on = False
        self._kinds = kinds
        self._unsub_timer: CALLBACK_TYPE | None = None

    async def async_added_to_hass(self) -> None:
        """Listen for cloud events while the entity is enabled."""
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.add_event_listener(self._handle_event))
        self.async_on_remove(self._cancel_timer)

    @callback
    def _handle_event(self, kind: str) -> None:
        """Turn on for a matching event and restart the hold timer."""
        if kind not in self._kinds:
            return
        self._attr_is_on = True
        self.async_write_ha_state()
        self._cancel_timer()
        self._unsub_timer = async_call_later(
            self.hass, MOTION_HOLD_SECONDS, self._turn_off
        )

    @callback
    def _turn_off(self, _now: datetime) -> None:
        """Turn off after the hold time with no new matching event."""
        self._unsub_timer = None
        self._attr_is_on = False
        self.async_write_ha_state()

    @callback
    def _cancel_timer(self) -> None:
        """Stop a pending turn-off, on re-trigger or when the entity is removed."""
        if self._unsub_timer is not None:
            self._unsub_timer()
            self._unsub_timer = None
