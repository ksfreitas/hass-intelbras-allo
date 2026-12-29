"""Base entity for Intelbras Allo."""

from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DEFAULT_MODEL, DOMAIN, DP_FIRMWARE, DP_MAC, MANUFACTURER
from .coordinator import AlloCoordinator


class AlloEntity(CoordinatorEntity[AlloCoordinator]):
    """Common device info and naming for all Allo entities."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: AlloCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.sn}_{key}"
        data = coordinator.data or {}
        connections: set[tuple[str, str]] = set()
        mac = data.get(DP_MAC)
        if isinstance(mac, str) and ":" in mac:
            connections = {(CONNECTION_NETWORK_MAC, mac)}
        firmware = data.get(DP_FIRMWARE)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.sn)},
            connections=connections,
            manufacturer=MANUFACTURER,
            model=DEFAULT_MODEL,
            name=coordinator.config_entry.title,
            sw_version=str(firmware) if firmware else None,
        )
