"""Sensor platform for E-REDES integration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfEnergy, UnitOfPower
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, SENSOR_ENERGY, SENSOR_POWER
from .coordinator import ERedesCoordinator, ERedesCoordinatorData
from .eredes_api import LISBON

if TYPE_CHECKING:
    from collections.abc import Callable

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from . import ERedesConfigEntry


@dataclass(frozen=True, kw_only=True)
class ERedesSensorEntityDescription(SensorEntityDescription):
    """Describes E-REDES sensor entity."""

    value_fn: Callable[[ERedesCoordinatorData], float | None]


SENSOR_DESCRIPTIONS: tuple[ERedesSensorEntityDescription, ...] = (
    ERedesSensorEntityDescription(
        key=SENSOR_ENERGY,
        translation_key="energy",
        name="Daily Energy",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=3,
        value_fn=lambda data: data.today_kwh,  # yesterday's data due to API delay
    ),
    ERedesSensorEntityDescription(
        key=SENSOR_POWER,
        translation_key="power",
        name="Power",
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        suggested_display_precision=0,
        value_fn=lambda data: data.current_power_w,
    ),
)


async def async_setup_entry(
    _hass: HomeAssistant,
    entry: ERedesConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up E-REDES sensor entities."""
    coordinator = entry.runtime_data.coordinator

    async_add_entities(
        ERedesSensor(coordinator, description) for description in SENSOR_DESCRIPTIONS
    )


class ERedesSensor(CoordinatorEntity[ERedesCoordinator], SensorEntity):
    """Representation of an E-REDES sensor."""

    entity_description: ERedesSensorEntityDescription
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: ERedesCoordinator,
        description: ERedesSensorEntityDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.cpe}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.cpe)},
            name=f"E-REDES Meter {coordinator.cpe[-8:]}",
            manufacturer="E-REDES",
            model="Smart Meter",
            configuration_url="https://balcaodigital.e-redes.pt",
        )

    @property
    def native_value(self) -> float | None:
        """Return the state of the sensor."""
        if self.coordinator.data is None:
            return None  # type: ignore[unreachable]
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def last_reset(self) -> datetime | None:
        """Return the last reset time (start of yesterday in Europe/Lisbon)."""
        if self.entity_description.key == SENSOR_ENERGY:
            ref = (
                self.coordinator.data.last_update
                if self.coordinator.data is not None
                else datetime.now(LISBON)
            )
            ref_date = (
                ref.astimezone(LISBON).date() if ref.tzinfo is not None else ref.date()
            )
            yesterday = ref_date - timedelta(days=1)
            return datetime(
                yesterday.year, yesterday.month, yesterday.day, tzinfo=LISBON
            )
        return None

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return super().available and self.coordinator.data is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return extra state attributes."""
        if self.coordinator.data is None:
            return None  # type: ignore[unreachable]

        attrs: dict[str, Any] = {
            "cpe": self.coordinator.cpe,
            "last_update": self.coordinator.data.last_update.isoformat(),
        }

        if (
            self.entity_description.key == SENSOR_POWER
            and self.coordinator.data.last_reading
        ):
            attrs["reading_timestamp"] = (
                self.coordinator.data.last_reading.timestamp.isoformat()
            )

        return attrs
