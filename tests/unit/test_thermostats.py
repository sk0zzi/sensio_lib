"""Tests for the Thermostat device class."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from sensio_lib.message import RsnMessage
from sensio_lib.thermostat import Thermostat, ThermostatMode, ThermostatState


def _make_socket_manager():
    """Return a mock SocketManager with an async send_command."""
    sm = MagicMock()
    sm.send_command = AsyncMock()
    return sm


def _make_thermostat(**kwargs) -> Thermostat:
    defaults = {
        "unique_id": "11673",
        "name": "Bad Kjeller Thermostat",
        "zone_id": "z-bad",
        "thermostat_address": 11673,
        "therm_sc_address": 12860,
        "set_heat_address": 13701,
        "therm_cur_address": 12812,
        "relay_address": 15680,
        "error_mode_address": 13014,
        "last_hour_heating_address": 105631,
        "min_temp": 5.0,
        "max_temp": 35.0,
        "socket_manager": _make_socket_manager(),
        "zone_name": "Bad Kjeller",
    }
    defaults.update(kwargs)
    return Thermostat(**defaults)


def _rsn(
    address: int,
    type_code: int,
    field_a: float,
    field_b: float,
    field_c: float = 0.0,
    field_d: float | None = None,
) -> RsnMessage:
    return RsnMessage(
        address=address,
        name="test",
        type_code=type_code,
        flag=1,
        field_a=field_a,
        field_b=field_b,
        field_c=field_c,
        field_d=field_d,
    )


class TestThermostatInitialState:
    def test_initial_state_is_unknown(self):
        t = _make_thermostat()
        assert t.state == ThermostatState.UNKNOWN
        assert t.is_heating is None
        assert t.in_error_mode is False
        assert t.last_hour_heating is None
        assert t.has_humidity is False
        assert t.humidity is None

    def test_has_humidity_true_when_address_configured(self):
        t = _make_thermostat(humidity_address=11567)
        assert t.has_humidity is True
        assert t.humidity is None

    def test_initial_temperatures_are_none(self):
        t = _make_thermostat()
        assert t.current_temperature is None
        assert t.target_temperature is None
        assert t.local_offset is None
        assert t.effective_target_temperature is None

    def test_bounds_and_step(self):
        t = _make_thermostat(min_temp=5.0, max_temp=35.0)
        assert t.min_temp == 5.0
        assert t.max_temp == 35.0
        assert t.temp_step == 0.5
        assert t.zone_name == "Bad Kjeller"

    def test_repr_when_unknown(self):
        t = _make_thermostat()
        r = repr(t)
        assert "Bad Kjeller Thermostat" in r
        assert "unknown" in r


class TestSetTemperature:
    @pytest.mark.asyncio
    async def test_sends_set_value_then_new_state_for_default_mode(self):
        sm = _make_socket_manager()
        t = _make_thermostat(
            therm_sc_address=12860, set_heat_address=13701, socket_manager=sm
        )

        await t.set_temperature(22.0)

        calls = sm.send_command.call_args_list
        assert len(calls) == 3
        assert calls[0].args[0] == "set_value 12860 0 22"
        assert calls[1].args[0] == "new_state 13701 0"
        assert calls[2].args[0] == "d_obj 12860"

    @pytest.mark.asyncio
    async def test_supports_half_degree_steps(self):
        sm = _make_socket_manager()
        t = _make_thermostat(
            therm_sc_address=12860, set_heat_address=13701, socket_manager=sm
        )

        await t.set_temperature(22.5)

        calls = sm.send_command.call_args_list
        assert calls[0].args[0] == "set_value 12860 0 22.5"
        assert calls[1].args[0] == "new_state 13701 0"

    @pytest.mark.asyncio
    async def test_rounds_to_nearest_half_degree(self):
        sm = _make_socket_manager()
        t = _make_thermostat(therm_sc_address=12860, socket_manager=sm)

        await t.set_temperature(21.3)

        assert sm.send_command.call_args_list[0].args[0] == "set_value 12860 0 21.5"

    @pytest.mark.asyncio
    async def test_uses_active_mode_index_from_therm_cur(self):
        sm = _make_socket_manager()
        t = _make_thermostat(
            therm_sc_address=12860,
            therm_cur_address=12812,
            set_heat_address=13701,
            socket_manager=sm,
        )
        # Simulate ThermCur reporting mode 1 (Saving)
        t.update_from_rsn(_rsn(12812, type_code=23, field_a=0, field_b=1.0))

        await t.set_temperature(20.0)

        calls = sm.send_command.call_args_list
        assert calls[0].args[0] == "set_value 12860 1 20"
        assert calls[1].args[0] == "new_state 13701 0"

    @pytest.mark.asyncio
    async def test_clamps_below_min_temp(self):
        sm = _make_socket_manager()
        t = _make_thermostat(therm_sc_address=12860, min_temp=5.0, socket_manager=sm)

        await t.set_temperature(2.0)

        assert sm.send_command.call_args_list[0].args[0] == "set_value 12860 0 5"

    @pytest.mark.asyncio
    async def test_clamps_above_max_temp(self):
        sm = _make_socket_manager()
        t = _make_thermostat(therm_sc_address=12860, max_temp=35.0, socket_manager=sm)

        await t.set_temperature(42.0)

        assert sm.send_command.call_args_list[0].args[0] == "set_value 12860 0 35"


class TestQueryState:
    @pytest.mark.asyncio
    async def test_queries_therm_cur_error_mode_last_hour_heating_and_thermostat_addresses(self):
        sm = _make_socket_manager()
        t = _make_thermostat(
            thermostat_address=11673,
            therm_cur_address=12812,
            error_mode_address=13014,
            last_hour_heating_address=105631,
            socket_manager=sm,
        )

        await t.query_state()

        calls = sm.send_command.call_args_list
        assert len(calls) == 5
        assert calls[0].args[0] == "d_obj 12812"
        assert calls[1].args[0] == "d_obj 13014"
        assert calls[2].args[0] == "d_obj 105631"
        assert calls[3].args[0] == "d_obj 11673"
        assert calls[4].args[0] == "d_obj 12860"

    @pytest.mark.asyncio
    async def test_queries_humidity_address_when_configured(self):
        sm = _make_socket_manager()
        t = _make_thermostat(
            thermostat_address=11673,
            therm_cur_address=12812,
            error_mode_address=13014,
            last_hour_heating_address=105631,
            humidity_address=11567,
            socket_manager=sm,
        )

        await t.query_state()

        calls = [c.args[0] for c in sm.send_command.call_args_list]
        assert calls == [
            "d_obj 12812",
            "d_obj 13014",
            "d_obj 105631",
            "d_obj 11567",
            "d_obj 11673",
            "d_obj 12860",
        ]

    @pytest.mark.asyncio
    async def test_queries_only_thermostat_when_optional_addresses_are_none(self):
        sm = _make_socket_manager()
        t = _make_thermostat(
            thermostat_address=11673,
            therm_cur_address=None,
            error_mode_address=None,
            last_hour_heating_address=None,
            socket_manager=sm,
        )

        await t.query_state()

        calls = [c.args[0] for c in sm.send_command.call_args_list]
        assert calls == ["d_obj 11673", "d_obj 12860"]


class TestUpdateFromRsn:
    def test_type7_updates_temps_and_heating_state(self):
        t = _make_thermostat()
        changed = t.update_from_rsn(
            _rsn(11673, type_code=7, field_a=1.0, field_b=21.0, field_c=19.6)
        )

        assert changed is True
        assert t.state == ThermostatState.HEATING
        assert t.is_heating is True
        assert t.target_temperature == 21.0
        assert t.current_temperature == 19.6

    def test_type7_idle_state(self):
        t = _make_thermostat()
        changed = t.update_from_rsn(
            _rsn(11673, type_code=7, field_a=0.0, field_b=22.0, field_c=24.5)
        )

        assert changed is True
        assert t.state == ThermostatState.IDLE
        assert t.is_heating is False
        assert t.target_temperature == 22.0
        assert t.current_temperature == 24.5

    def test_type7_local_offset_and_effective_target(self):
        t = _make_thermostat()
        changed = t.update_from_rsn(
            _rsn(
                11673,
                type_code=7,
                field_a=0.0,
                field_b=20.0,
                field_c=17.7,
                field_d=-3.1,
            )
        )

        assert changed is True
        assert t.target_temperature == 20.0
        assert t.local_offset == -3.1
        assert t.effective_target_temperature == 16.9

        # Same values including offset -> no change
        assert (
            t.update_from_rsn(
                _rsn(
                    11673,
                    type_code=7,
                    field_a=0.0,
                    field_b=20.0,
                    field_c=17.7,
                    field_d=-3.1,
                )
            )
            is False
        )

        # Turning only the local wheel triggers an update
        changed = t.update_from_rsn(
            _rsn(
                11673,
                type_code=7,
                field_a=0.0,
                field_b=20.0,
                field_c=17.7,
                field_d=1.3,
            )
        )
        assert changed is True
        assert t.local_offset == 1.3
        assert t.effective_target_temperature == 21.3

    def test_type7_no_change_returns_false(self):
        t = _make_thermostat()
        t.update_from_rsn(
            _rsn(11673, type_code=7, field_a=0.0, field_b=22.0, field_c=24.5)
        )

        changed = t.update_from_rsn(
            _rsn(11673, type_code=7, field_a=0.0, field_b=22.0, field_c=24.5)
        )
        assert changed is False

    def test_type8_relay_updates_heating_state(self):
        t = _make_thermostat()
        t.update_from_rsn(
            _rsn(11673, type_code=7, field_a=0.0, field_b=22.0, field_c=24.5)
        )
        assert t.is_heating is False

        changed = t.update_from_rsn(_rsn(15680, type_code=8, field_a=1.0, field_b=0.0))
        assert changed is True
        assert t.is_heating is True
        assert t.state == ThermostatState.HEATING

    def test_type8_relay_unchanged_returns_false(self):
        t = _make_thermostat()
        t.update_from_rsn(_rsn(15680, type_code=8, field_a=1.0, field_b=0.0))
        changed = t.update_from_rsn(_rsn(15680, type_code=8, field_a=1.0, field_b=0.0))
        assert changed is False

    def test_repr_shows_temperatures_after_update(self):
        t = _make_thermostat()
        t.update_from_rsn(
            _rsn(11673, type_code=7, field_a=1.0, field_b=21.5, field_c=19.2)
        )
        r = repr(t)
        assert "19.2°C" in r
        assert "21.5°C" in r
        assert "heating" in r

    def test_error_mode_hides_current_temperature_and_restores_when_cleared(self):
        t = _make_thermostat(error_mode_address=13014)
        t.update_from_rsn(
            _rsn(11673, type_code=7, field_a=0.0, field_b=25.0, field_c=27.5)
        )
        assert t.current_temperature == 27.5
        assert t.in_error_mode is False

        # Adaptive pre-heating status (5.0) must not trigger error mode
        changed = t.update_from_rsn(
            _rsn(13014, type_code=23, field_a=0.0, field_b=5.0)
        )
        assert changed is False
        assert t.in_error_mode is False
        assert t.current_temperature == 27.5

        # Enter error mode -> current_temperature becomes None
        changed = t.update_from_rsn(
            _rsn(13014, type_code=23, field_a=0.0, field_b=1.0)
        )
        assert changed is True
        assert t.in_error_mode is True
        assert t.current_temperature is None
        assert t.target_temperature == 25.0
        assert "error_mode=True" in repr(t)

        # Duplicate error mode message returns False
        assert (
            t.update_from_rsn(_rsn(13014, type_code=23, field_a=0.0, field_b=1.0))
            is False
        )

        # Clear error mode -> current_temperature restored
        changed = t.update_from_rsn(
            _rsn(13014, type_code=23, field_a=0.0, field_b=0.0)
        )
        assert changed is True
        assert t.in_error_mode is False
        assert t.current_temperature == 27.5

    def test_last_hour_heating_updates_and_returns_false_when_unchanged(self):
        t = _make_thermostat(last_hour_heating_address=105631)
        assert t.last_hour_heating is None

        # Power arrives before heating state is known -> still None until state is known
        changed = t.update_from_rsn(
            _rsn(105631, type_code=23, field_a=0.0, field_b=542.8)
        )
        assert changed is True
        assert t.last_hour_heating is None

        # Thermostat enters HEATING state -> reports 542.8 W
        t.update_from_rsn(_rsn(200, type_code=7, field_a=1.0, field_b=22.0, field_c=21.0))
        assert t.last_hour_heating == 542.8

        # Duplicate value returns False
        assert (
            t.update_from_rsn(_rsn(105631, type_code=23, field_a=0.0, field_b=542.8))
            is False
        )

        # Thermostat enters IDLE state -> reports 0.0 W even if register holds 542.8
        t.update_from_rsn(_rsn(200, type_code=7, field_a=0.0, field_b=22.0, field_c=22.0))
        assert t.last_hour_heating == 0.0

        # Thermostat enters HEATING again -> reports stored power
        t.update_from_rsn(_rsn(200, type_code=7, field_a=1.0, field_b=22.0, field_c=21.0))
        assert t.last_hour_heating == 542.8

        # Updated to 0.0 returns True
        changed = t.update_from_rsn(
            _rsn(105631, type_code=23, field_a=0.0, field_b=0.0)
        )
        assert changed is True
        assert t.last_hour_heating == 0.0

    def test_type10_humidity_updates_and_returns_false_when_unchanged(self):
        t = _make_thermostat(humidity_address=11567)
        assert t.humidity is None

        changed = t.update_from_rsn(
            _rsn(11567, type_code=10, field_a=0.0, field_b=54.8)
        )
        assert changed is True
        assert t.humidity == 54.8

        # Duplicate value returns False
        assert (
            t.update_from_rsn(_rsn(11567, type_code=10, field_a=0.0, field_b=54.8))
            is False
        )

        # Unrelated type 10 address is ignored
        assert (
            t.update_from_rsn(_rsn(99999, type_code=10, field_a=0.0, field_b=60.0))
            is False
        )
        assert t.humidity == 54.8


class TestModeSetpoints:
    def test_slots_unknown_until_read(self):
        t = _make_thermostat()
        assert t.comfort_temperature is None
        assert t.saving_temperature is None
        assert t.frost_protection_temperature is None
        assert t.active_mode is None

    def test_therm_sc_snapshot_updates_slots(self):
        """SSN <addr> M_<Name>_Sc 23 1 0 <comfort> <saving> <frost> (seen on an SC-1)."""
        t = _make_thermostat(therm_sc_address=12860)
        changed = t.update_from_rsn(_rsn(12860, 23, 0.0, 21.0, 18.0, 10.0))
        assert changed is True
        assert t.comfort_temperature == 21.0
        assert t.saving_temperature == 18.0
        assert t.frost_protection_temperature == 10.0
        assert t.mode_temperature(ThermostatMode.SAVING) == 18.0
        assert t.update_from_rsn(_rsn(12860, 23, 0.0, 21.0, 18.0, 10.0)) is False

    def test_therm_sc_rsn_after_set_value_updates_one_slot(self):
        """RSN <addr> M_<Name>_Sc 23 1 <slot> <value>, sent after set_value."""
        t = _make_thermostat(therm_sc_address=12860)
        t.update_from_rsn(_rsn(12860, 23, 1.0, 21.0, 18.0, 10.0))
        assert t.update_from_rsn(_rsn(12860, 23, 0.0, 21.5)) is True
        assert (t.comfort_temperature, t.saving_temperature, t.frost_protection_temperature) == (21.5, 18.0, 10.0)
        assert t.update_from_rsn(_rsn(12860, 23, 7.0, 30.0)) is False

    def test_active_mode_change_is_reported(self):
        t = _make_thermostat(therm_cur_address=12812)
        assert t.update_from_rsn(_rsn(12812, 23, 0.0, 1.0)) is True
        assert t.active_mode == ThermostatMode.SAVING
        assert t.update_from_rsn(_rsn(12812, 23, 0.0, 1.0)) is False

    @pytest.mark.asyncio
    async def test_inactive_slot_is_written_without_set_heat(self):
        """new_state on SetHeat would make the written slot active, so it is not sent."""
        sm = _make_socket_manager()
        t = _make_thermostat(therm_sc_address=12860, set_heat_address=13701, socket_manager=sm)
        t.update_from_rsn(_rsn(12812, 23, 0.0, 0.0))  # Comfort active

        await t.set_mode_temperature(ThermostatMode.SAVING, 17.3)

        calls = [c.args[0] for c in sm.send_command.call_args_list]
        assert calls == ["set_value 12860 1 17.5", "d_obj 12860"]

    @pytest.mark.asyncio
    async def test_active_slot_is_written_with_set_heat(self):
        sm = _make_socket_manager()
        t = _make_thermostat(therm_sc_address=12860, set_heat_address=13701, socket_manager=sm)
        t.update_from_rsn(_rsn(12812, 23, 0.0, 1.0))  # Saving active

        await t.set_mode_temperature(ThermostatMode.SAVING, 18)

        calls = [c.args[0] for c in sm.send_command.call_args_list]
        assert calls == ["set_value 12860 1 18", "new_state 13701 0", "d_obj 12860"]

    @pytest.mark.asyncio
    async def test_set_temperature_uses_active_slot(self):
        sm = _make_socket_manager()
        t = _make_thermostat(therm_cur_address=12812, therm_sc_address=12860, socket_manager=sm)
        t.update_from_rsn(_rsn(12812, 23, 0.0, 1.0))  # Saving active

        await t.set_temperature(18.0)

        assert sm.send_command.call_args_list[0].args[0] == "set_value 12860 1 18"

    @pytest.mark.asyncio
    async def test_set_mode_temperature_rejects_unknown_slot(self):
        t = _make_thermostat()
        with pytest.raises(ValueError):
            await t.set_mode_temperature(3, 20.0)


class TestUnknownActiveMode:
    @pytest.mark.asyncio
    async def test_set_mode_temperature_sends_no_set_heat_before_therm_cur_is_read(self):
        sm = _make_socket_manager()
        t = _make_thermostat(therm_sc_address=12860, set_heat_address=13701, socket_manager=sm)

        await t.set_mode_temperature(ThermostatMode.COMFORT, 21)

        calls = [c.args[0] for c in sm.send_command.call_args_list]
        assert calls == ["set_value 12860 0 21", "d_obj 12860"]

    @pytest.mark.asyncio
    async def test_set_temperature_falls_back_to_slot_0_with_set_heat(self):
        sm = _make_socket_manager()
        t = _make_thermostat(therm_sc_address=12860, set_heat_address=13701, socket_manager=sm)

        await t.set_temperature(21)

        calls = [c.args[0] for c in sm.send_command.call_args_list]
        assert calls == ["set_value 12860 0 21", "new_state 13701 0", "d_obj 12860"]

    def test_first_therm_cur_read_is_a_change(self):
        t = _make_thermostat(therm_cur_address=12812)
        assert t.update_from_rsn(_rsn(12812, 23, 0.0, 0.0)) is True
        assert t.active_mode == ThermostatMode.COMFORT
