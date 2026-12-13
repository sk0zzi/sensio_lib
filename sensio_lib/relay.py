"""Shared on/off control and state feedback for Sensio relays."""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING

from sensio_lib.const import RSN_TYPE_RELAY
from sensio_lib.device import Device

if TYPE_CHECKING:
    from sensio_lib.message import RsnMessage
    from sensio_lib.socket_manager import SocketManager


class RelayState(Enum):
    """Possible states for a relay."""

    ON = "on"
    OFF = "off"
    UNKNOWN = "unknown"


class Relay(Device):
    """Shared control and confirmed state for lighting and non-lighting relays."""

    def __init__(
        self,
        unique_id: str,
        name: str,
        zone_id: str,
        on_address: int,
        off_address: int,
        socket_manager: SocketManager,
        relay_address: int | None = None,
        zone_name: str | None = None,
    ) -> None:
        super().__init__(unique_id, name, zone_id, socket_manager, zone_name=zone_name)
        self._on_address = on_address
        self._off_address = off_address
        self._relay_address = relay_address
        self._state = RelayState.UNKNOWN

    @property
    def state(self) -> RelayState:
        """Return the current relay state."""
        return self._state

    @property
    def is_on(self) -> bool | None:
        """Return True if on, False if off, or None if unknown."""
        if self._state == RelayState.UNKNOWN:
            return None
        return self._state == RelayState.ON

    async def turn_on(self) -> None:
        """Send the on command without changing the confirmed state."""
        await self._socket_manager.send_command(f"new_state {self._on_address} 0")

    async def turn_off(self) -> None:
        """Send the off command without changing the confirmed state."""
        await self._socket_manager.send_command(f"new_state {self._off_address} 0")

    async def query_state(self) -> None:
        """Ask the hub for the current relay state if it has a status address."""
        if self._relay_address is not None:
            await self._socket_manager.send_command(f"d_obj {self._relay_address}")

    def update_from_rsn(self, message: RsnMessage) -> bool:
        """Apply type 8 feedback and return whether the state changed."""
        if message.type_code != RSN_TYPE_RELAY:
            return False

        new_state = RelayState.ON if message.field_a > 0 else RelayState.OFF
        if new_state == self._state:
            return False

        self._state = new_state
        return True

    def __repr__(self) -> str:
        return f"{type(self).__name__}(name={self._name!r}, state={self._state.value})"
