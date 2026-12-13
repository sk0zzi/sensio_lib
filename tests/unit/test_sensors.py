"""Tests for the Sensor device class."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from sensio_lib.message import RsnMessage
from sensio_lib.sensor import Sensor, SensorKind, SensorState


def _make_socket_manager():
    """Return a mock SocketManager with an async send_command."""
    sm = MagicMock()
    sm.send_command = AsyncMock()
    return sm


def _make_sensor(**kwargs) -> Sensor:
    defaults = {
        "unique_id": "19104",
        "name": "Oppvaskmaskin",
        "zone_id": "z-kjokken",
        "address": 19104,
        "kind": SensorKind.POWER,
        "unit": "W",
        "socket_manager": _make_socket_manager(),
        "zone_name": "Kjøkken",
    }
    defaults.update(kwargs)
    return Sensor(**defaults)


def _rsn(
    address: int,
    type_code: int,
    field_a: float,
    field_b: float,
) -> RsnMessage:
    return RsnMessage(
        address=address,
        name="test",
        type_code=type_code,
        flag=1,
        field_a=field_a,
        field_b=field_b,
    )


class TestSensorInitialState:
    def test_initial_state_is_unknown(self):
        s = _make_sensor()
        assert s.state == SensorState.UNKNOWN
        assert s.value is None
        assert s.kind == SensorKind.POWER
        assert s.unit == "W"
        assert s.zone_name == "Kjøkken"

    def test_repr_when_unknown(self):
        s = _make_sensor()
        r = repr(s)
        assert "Oppvaskmaskin" in r
        assert "power" in r
        assert "unknown" in r


class TestSensorQueryAndUpdate:
    @pytest.mark.asyncio
    async def test_query_state_sends_d_obj(self):
        sm = _make_socket_manager()
        s = _make_sensor(address=19104, socket_manager=sm)

        await s.query_state()

        sm.send_command.assert_called_once_with("d_obj 19104")

    def test_type23_updates_value_and_state(self):
        s = _make_sensor()
        changed = s.update_from_rsn(_rsn(19104, type_code=23, field_a=0.0, field_b=1525.5))

        assert changed is True
        assert s.state == SensorState.ACTIVE
        assert s.value == 1525.5
        assert "1525.5 W" in repr(s)

    def test_type10_updates_value_and_state(self):
        s = _make_sensor(kind=SensorKind.CURRENT, unit="A", address=12409)
        changed = s.update_from_rsn(_rsn(12409, type_code=10, field_a=0.0, field_b=6.8))

        assert changed is True
        assert s.state == SensorState.ACTIVE
        assert s.value == 6.8

    def test_zero_reading_marks_active(self):
        s = _make_sensor()
        changed = s.update_from_rsn(_rsn(19104, type_code=23, field_a=0.0, field_b=0.0))

        assert changed is True
        assert s.state == SensorState.ACTIVE
        assert s.value == 0.0

    def test_negative_temperature_reading_supported(self):
        s = _make_sensor(kind=SensorKind.TEMPERATURE, unit="°C", address=20426)
        changed = s.update_from_rsn(_rsn(20426, type_code=10, field_a=0.0, field_b=-8.5))

        assert changed is True
        assert s.value == -8.5

    def test_unchanged_value_returns_false(self):
        s = _make_sensor()
        assert s.update_from_rsn(_rsn(19104, type_code=23, field_a=0.0, field_b=100.0)) is True
        assert s.update_from_rsn(_rsn(19104, type_code=23, field_a=0.0, field_b=100.0)) is False

    def test_ignores_non_sensor_message_types(self):
        s = _make_sensor()
        assert s.update_from_rsn(_rsn(19104, type_code=8, field_a=1.0, field_b=0.0)) is False
        assert s.state == SensorState.UNKNOWN
        assert s.value is None
