"""Tests for non-lighting output discovery and state feedback."""

from unittest.mock import AsyncMock, Mock, call

import pytest

from sensio_lib import Hub, Relay


IDENTITY = '<connect sn="TEST" ip="127.0.0.1" mac="" fw="" pid="TEST"/>'


def output_functions(zone="kitchen", group=8, start=1000):
    """Build a synthetic X1 output group in the order observed in cloud data."""
    return [
        {
            "subType": subtype,
            "subGroupId": group,
            "address": address,
            "zoneId": zone,
            "displayName": "Coffee relay",
        }
        for subtype, address in zip(
            ("outputOff", "outputOn", "outputStatus"), range(start, start + 3)
        )
    ]


def test_discover_separate_switches_when_group_id_is_reused():
    hub = Hub("127.0.0.1")
    hub._parse_devices({"functions": [
        *output_functions(),
        *output_functions(zone="utility", start=2000),
        {"subType": "memLightRoomCurSc", "subGroupId": 0, "address": 10,
         "zoneId": "kitchen", "displayName": "Kitchen Light Scene"},
    ]})
    kitchen, utility = hub.get_switches()
    assert isinstance(kitchen, Relay)
    assert kitchen.name == "Coffee relay"
    assert kitchen.zone_name == "Kitchen"
    assert utility.zone_id == "utility"
    assert kitchen.unique_id != utility.unique_id
    assert hub.get_lights() == []


@pytest.mark.parametrize("bad_group", ["incomplete", "ambiguous", "zero", "shared"])
def test_skip_unsafe_output_groups(bad_group):
    hub = Hub("127.0.0.1")
    functions = output_functions()
    if bad_group == "incomplete":
        functions.pop()
    elif bad_group == "ambiguous":
        functions.append({**functions[0], "address": 3000})
    elif bad_group == "zero":
        functions = output_functions(group=0)
    else:
        functions[0]["address"] = functions[1]["address"]
    hub._parse_devices({"functions": functions})
    assert hub.get_switches() == []


def test_do_not_replace_an_existing_light_status_address():
    hub = Hub("127.0.0.1")
    functions = output_functions()
    functions.extend(
        {"subType": kind, "subGroupId": 1, "address": addr,
         "displayName": "Existing light", "zoneId": "kitchen"}
        for kind, addr in (("light_on", 500), ("light_off", 501), ("light_relay", 1002))
    )
    hub._parse_devices({"functions": functions})
    assert hub.get_switches() == []
    assert hub._device_registry[1002] is hub.get_lights()[0]


@pytest.mark.asyncio
async def test_query_and_commands_wait_for_real_relay_feedback():
    hub = Hub("127.0.0.1")
    hub._socket_manager.send_command = AsyncMock()
    hub._parse_devices({"functions": output_functions()})
    callback = Mock()
    hub.set_state_callback(callback)
    hub._handle_message(IDENTITY)
    [switch] = hub.get_switches()

    await hub.query_state()
    await switch.turn_on()
    assert switch.is_on is None
    hub._handle_message("RSN 1001 Trigger_On 6 1 0 0")
    assert switch.is_on is None
    hub._handle_message("SSN 1002 Output_Status 8 1 1 0")
    assert switch.is_on is True
    hub._handle_message("RSN 1002 Output_Status 8 1 1 0")
    callback.assert_called_once_with(switch)

    await switch.turn_off()
    assert switch.is_on is True
    hub._handle_message("RSN 1002 Output_Status 8 1 0 0")
    assert switch.is_on is False
    assert callback.call_args_list == [call(switch), call(switch)]
    assert hub._socket_manager.send_command.await_args_list == [
        call("d_obj 1002"), call("new_state 1001 0"), call("new_state 1000 0"),
    ]
