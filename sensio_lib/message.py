"""Message parsing for the Sensio hub protocol.

Parses raw hub strings (after \\x01..\\x02 framing is stripped) into typed
Python objects. The hub sends several message types; we currently only
act on RSN messages, but the parser is designed to be extended.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass

from sensio_lib.exceptions import SensioConnectionError


@dataclass
class HubIdentity:
    """Identity information parsed from the <connect .../> XML on TCP connect.

    The hub sends this XML tag as the very first message after a TCP
    connection is established.
    """

    serial: str
    ip: str
    mac: str  # "" when the hub doesn't send one (older SC-1 firmware)
    firmware: str
    product_id: str


@dataclass
class RsnMessage:
    """A single RSN/SSN status message from the hub.

    RSN messages report state changes for devices, sensors, timers, etc.
    SSN messages have the same format and are returned in response to d_obj queries.
    Standard format (7 tokens): RSN <address> <name> <type_code> <flag> <field_a> <field_b>
    Thermostat format (9 tokens, type 7):
        RSN <address> <name> 7 <flag> <field_a> <field_b> <field_c> <field_d>
    """

    address: int
    name: str
    type_code: int
    flag: int
    field_a: float
    field_b: float
    field_c: float = 0.0
    field_d: float | None = None
    is_snapshot: bool = False


def parse_hub_identity(raw: str) -> HubIdentity:
    """Parse the <connect .../> XML tag sent by the hub on TCP connect.

    Args:
        raw: The raw string content (framing already stripped).

    Returns:
        HubIdentity with serial, IP, MAC, firmware, and product ID.

    Raises:
        SensioConnectionError: If the string is not a valid Sensio
            connect tag (wrong element, missing attributes, garbled).
    """
    try:
        root = ET.fromstring(raw.strip())
    except ET.ParseError as err:
        raise SensioConnectionError(
            f"Hub did not send valid XML on connect: {err}"
        ) from err

    if root.tag != "connect":
        raise SensioConnectionError(
            f"Expected <connect> element, got <{root.tag}>"
        )

    try:
        return HubIdentity(
            serial=root.attrib["sn"],
            ip=root.attrib["ip"],
            # Older SC-1 firmware (e.g. "SC-1 6.2.0-2 Dec 05 2018") sends no mac attribute.
            mac=root.attrib.get("mac", ""),
            firmware=root.attrib["fw"],
            product_id=root.attrib["pid"],
        )
    except KeyError as err:
        raise SensioConnectionError(
            f"Connect tag missing required attribute: {err}"
        ) from err


def parse_rsn_message(raw: str) -> RsnMessage | None:
    """Parse an RSN or SSN status message from the hub.

    Standard format (7 tokens): ``RSN <address> <name> <type> <flag> <a> <b>``
    Thermostat format (9 tokens, type 7):
        ``RSN <address> <name> 7 <flag> <is_heating> <target_temp> <current_temp> <local_offset>``
    Any other message type returns None.

    Args:
        raw: The raw string content (framing already stripped).

    Returns:
        An RsnMessage if the string is a valid RSN/SSN line, or None for
        any other message type (PANEL_BRIGHTNESS, end, x_bm_st, etc.).
        Returning None allows the caller to silently skip non-RSN messages.
    """
    parts = raw.strip().split()
    if len(parts) not in (7, 9) or parts[0] not in ("RSN", "SSN"):
        return None

    try:
        field_c = float(parts[7]) if len(parts) == 9 else 0.0
        field_d = float(parts[8]) if len(parts) == 9 else None
        return RsnMessage(
            address=int(parts[1]),
            name=parts[2],
            type_code=int(parts[3]),
            flag=int(parts[4]),
            field_a=float(parts[5]),
            field_b=float(parts[6]),
            field_c=field_c,
            field_d=field_d,
            is_snapshot=(parts[0] == "SSN"),
        )
    except (ValueError, IndexError):
        return None
