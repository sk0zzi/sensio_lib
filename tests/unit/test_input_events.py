"""Tests for stateless type-11 push-button input events."""

from unittest.mock import AsyncMock, patch

import pytest

from sensio_lib import Hub, InputAction, InputEvent
from sensio_lib.message import parse_rsn_message


VALID_CONNECT_XML = '<connect sn="SN1" ip="10.0.0.1" mac="aa:bb" fw="1.0" pid="X1"/>'


def test_parse_rsn_vs_ssn_snapshot_flag():
    rsn = parse_rsn_message("RSN 161676 IN_Lasdorer 11 0 1 0")
    ssn = parse_rsn_message("SSN 161676 IN_Lasdorer 11 0 1 0")
    assert rsn is not None and rsn.is_snapshot is False
    assert ssn is not None and ssn.is_snapshot is True


@pytest.mark.parametrize(
    ("code", "expected_action"),
    [
        (0, InputAction.SHORT_DOWN),
        (1, InputAction.SHORT_UP),
        (2, InputAction.HOLD_UP_START),
        (3, InputAction.HOLD_UP_STOP),
        (4, InputAction.HOLD_DOWN_START),
        (5, InputAction.HOLD_DOWN_STOP),
    ],
)
def test_hub_dispatches_live_input_actions(code, expected_action):
    hub = Hub("127.0.0.1")
    received: list[InputEvent] = []
    hub.set_input_callback(received.append)
    hub._parse_devices({"functions": []})

    hub._handle_message(VALID_CONNECT_XML)
    hub._handle_message(f"RSN 161676 IN_Lasdorer 11 0 {code} 0")

    assert received == [
        InputEvent(
            address=161676,
            name="IN_Lasdorer",
            action=expected_action,
            raw_code=code,
        )
    ]


def test_hub_forwards_repeated_identical_presses_and_skips_snapshots_and_binary_status():
    hub = Hub("127.0.0.1")
    received: list[InputEvent] = []
    hub.set_input_callback(received.append)
    hub._parse_devices(
        {
            "functions": [
                {
                    "address": 162633,
                    "subType": "binaryStatus",
                    "name": "IN_Vaskerom_Drstatus",
                    "displayName": "Dør status",
                    "zoneId": "z1",
                    "subGroupId": 135,
                }
            ]
        }
    )

    hub._handle_message(VALID_CONNECT_XML)
    # Repeated identical short_down presses both fire.
    hub._handle_message("RSN 161676 IN_Lasdorer 11 0 0 0")
    hub._handle_message("RSN 161676 IN_Lasdorer 11 0 0 0")
    # SSN snapshot dump does not fire.
    hub._handle_message("SSN 161676 IN_Lasdorer 11 0 0 0")
    # binaryStatus door sensor excluded by name even if address shifted from 162633 -> 162483.
    hub._handle_message("RSN 162483 IN_Vaskerom_Drstatus 11 0 1 0")
    # Unknown action code ignored.
    hub._handle_message("RSN 161676 IN_Lasdorer 11 0 9 0")

    assert len(received) == 2
    assert all(ev.action == InputAction.SHORT_DOWN for ev in received)


@pytest.mark.asyncio
async def test_query_state_does_not_query_input_switches():
    hub = Hub("127.0.0.1")
    with (
        patch.object(hub._socket_manager, "connect", new=AsyncMock()),
        patch.object(hub._socket_manager, "start_listener", new=AsyncMock()),
        patch.object(hub._socket_manager, "send_command", new=AsyncMock()) as send_cmd,
    ):
        hub._parse_devices({"functions": []})
        await hub.query_state()
        send_cmd.assert_not_awaited()
