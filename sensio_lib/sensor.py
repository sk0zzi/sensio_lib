"""Read-only sensor and meter device for Sensio analogue and energy telemetry."""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING

from sensio_lib.const import RSN_TYPE_MEMORY, RSN_TYPE_SENSOR
from sensio_lib.device import Device
from sensio_lib.socket_manager import SocketManager

if TYPE_CHECKING:
    from sensio_lib.message import RsnMessage


class SensorKind(Enum):
    """Supported physical measurement types for a Sensio sensor."""

    POWER = "power"
    ENERGY = "energy"
    CURRENT = "current"
    TEMPERATURE = "temperature"
    HUMIDITY = "humidity"


class SensorState(Enum):
    """Availability states for a sensor."""

    ACTIVE = "active"
    UNKNOWN = "unknown"


class Sensor(Device):
    """Represents a Sensio read-only analogue or energy meter sensor.

    State is updated from RSN/SSN type 23 (memory/value, e.g. M_Watt* /
    M_*SmartMeter*) or type 10 (analogue sensor, e.g. TS_*) messages, where
    ``field_b`` carries the numeric measurement.
    """

    def __init__(
        self,
        unique_id: str,
        name: str,
        zone_id: str,
        address: int,
        kind: SensorKind,
        socket_manager: SocketManager,
        unit: str | None = None,
        zone_name: str | None = None,
    ) -> None:
        super().__init__(unique_id, name, zone_id, socket_manager, zone_name=zone_name)
        self._address = address
        self._kind = kind
        self._unit = unit
        self._value: float | None = None
        self._state = SensorState.UNKNOWN

    @property
    def kind(self) -> SensorKind:
        """Return the measurement kind of this sensor."""
        return self._kind

    @property
    def unit(self) -> str | None:
        """Return the measurement unit string (e.g. 'W', 'kWh', 'A', '°C', '%')."""
        return self._unit

    @property
    def state(self) -> SensorState:
        """Return the current availability state of the sensor."""
        return self._state

    @property
    def value(self) -> float | None:
        """Return the latest numeric reading, or None if unknown."""
        return self._value

    async def query_state(self) -> None:
        """Query the hub for the current sensor value."""
        await self._socket_manager.send_command(f"d_obj {self._address}")

    def update_from_rsn(self, message: RsnMessage) -> bool:
        """Update sensor value from an RSN or SSN message.

        Returns True if the value or state changed.
        """
        if message.type_code not in (RSN_TYPE_MEMORY, RSN_TYPE_SENSOR):
            return False

        new_value = message.field_b
        if new_value == self._value and self._state == SensorState.ACTIVE:
            return False

        self._value = new_value
        self._state = SensorState.ACTIVE
        return True

    def __repr__(self) -> str:
        unit_str = f" {self._unit}" if self._unit else ""
        val_str = f"{self._value}{unit_str}" if self._value is not None else "unknown"
        return (
            f"Sensor(name={self._name!r}, kind={self._kind.value},"
            f" value={val_str})"
        )
