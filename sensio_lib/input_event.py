"""Stateless push-button input event parsing for Sensio X1 controllers."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from sensio_lib.const import RSN_TYPE_INPUT

if TYPE_CHECKING:
    from sensio_lib.message import RsnMessage


class InputAction(StrEnum):
    """Action values emitted by Sensio/xComfort type-11 switch inputs."""

    SHORT_DOWN = "short_down"
    SHORT_UP = "short_up"
    HOLD_UP_START = "hold_up_start"
    HOLD_UP_STOP = "hold_up_stop"
    HOLD_DOWN_START = "hold_down_start"
    HOLD_DOWN_STOP = "hold_down_stop"


_ACTION_MAP: dict[int, InputAction] = {
    0: InputAction.SHORT_DOWN,
    1: InputAction.SHORT_UP,
    2: InputAction.HOLD_UP_START,
    3: InputAction.HOLD_UP_STOP,
    4: InputAction.HOLD_DOWN_START,
    5: InputAction.HOLD_DOWN_STOP,
}


@dataclass(frozen=True)
class InputEvent:
    """A live button press/hold/release event from a Sensio type-11 input."""

    address: int
    name: str
    action: InputAction
    raw_code: int


def extract_binary_status_names(functions: list[dict]) -> set[str]:
    """Return internal names for binaryStatus functions (e.g. door sensors)."""
    return {
        name
        for func in functions
        if func.get("subType") == "binaryStatus"
        and (name := (func.get("name") or "").strip())
    }


def parse_input_event(
    message: RsnMessage,
    excluded_names: set[str] | frozenset[str] = (),
) -> InputEvent | None:
    """Convert a live RSN type-11 message into an InputEvent, or None."""
    if message.type_code != RSN_TYPE_INPUT or message.is_snapshot:
        return None
    if message.name in excluded_names:
        return None
    if not message.field_a.is_integer():
        return None
    code = int(message.field_a)
    action = _ACTION_MAP.get(code)
    if action is None:
        return None
    return InputEvent(
        address=message.address,
        name=message.name,
        action=action,
        raw_code=code,
    )
