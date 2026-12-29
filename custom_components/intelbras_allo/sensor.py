"""Sensors for Intelbras Allo."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfInformation
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import AlloConfigEntry
from .const import (
    DP_FIRMWARE,
    DP_IP,
    DP_SD_TOTAL,
    DP_SD_USED,
    DP_WIFI_SIGNAL,
    MESSAGE_KINDS,
)
from .coordinator import AlloCoordinator
from .entity import AlloEntity


def _to_float(value: Any) -> float | None:
    """Parse a capacity like "59.449G" into gigabytes."""
    if value is None:
        return None
    text = str(value).strip().rstrip("Gg")
    try:
        return round(float(text), 3)
    except ValueError:
        return None


def _to_int(value: Any) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True, kw_only=True)
class AlloSensorDescription(SensorEntityDescription):
    """Describes an Allo sensor and how to read it from the shadow."""

    dp: str
    value_fn: Callable[[Any], Any] = lambda value: value


SENSORS: tuple[AlloSensorDescription, ...] = (
    AlloSensorDescription(
        key="wifi_signal",
        translation_key="wifi_signal",
        dp=DP_WIFI_SIGNAL,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:wifi",
        value_fn=_to_int,
    ),
    AlloSensorDescription(
        key="sd_total",
        translation_key="sd_total",
        dp=DP_SD_TOTAL,
        native_unit_of_measurement=UnitOfInformation.GIGABYTES,
        device_class=SensorDeviceClass.DATA_SIZE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_to_float,
    ),
    AlloSensorDescription(
        key="sd_used",
        translation_key="sd_used",
        dp=DP_SD_USED,
        native_unit_of_measurement=UnitOfInformation.GIGABYTES,
        device_class=SensorDeviceClass.DATA_SIZE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_to_float,
    ),
    AlloSensorDescription(
        key="firmware",
        translation_key="firmware",
        dp=DP_FIRMWARE,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    AlloSensorDescription(
        key="ip_address",
        translation_key="ip_address",
        dp=DP_IP,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:ip-network",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlloConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Allo sensors."""
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = [AlloLastEvent(coordinator)]
    entities.extend(AlloSensor(coordinator, description) for description in SENSORS)
    async_add_entities(entities)


class AlloSensor(AlloEntity, SensorEntity):
    """A sensor backed by one shadow DP."""

    entity_description: AlloSensorDescription

    def __init__(
        self, coordinator: AlloCoordinator, description: AlloSensorDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        data = self.coordinator.data or {}
        raw = data.get(self.entity_description.dp)
        if raw is None:
            return None
        return self.entity_description.value_fn(raw)


class AlloLastEvent(AlloEntity, SensorEntity):
    """Time of the newest cloud message, with its kind and code as attributes."""

    _attr_translation_key = "last_event"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: AlloCoordinator) -> None:
        super().__init__(coordinator, "last_event")

    @property
    def native_value(self) -> datetime | None:
        message = self.coordinator.last_message
        if message is None:
            return None
        try:
            moment = datetime.strptime(message.time, "%Y%m%d%H%M%S")
        except ValueError:
            return None
        return moment.replace(tzinfo=dt_util.DEFAULT_TIME_ZONE)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        message = self.coordinator.last_message
        if message is None:
            return None
        kind = MESSAGE_KINDS.get(message.code, "other")
        return {"type": kind, "code": message.code}
