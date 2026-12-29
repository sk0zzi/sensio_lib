"""Hub for local control of the Sensio smart house system."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from sensio_lib.exceptions import SensioConnectionError
from sensio_lib.dimmer import Dimmer
from sensio_lib.input_event import (
    InputEvent,
    extract_binary_status_names,
    parse_input_event,
)
from sensio_lib.light import Light
from sensio_lib.message import HubIdentity, parse_hub_identity, parse_rsn_message
from sensio_lib.relay import Relay
from sensio_lib.scene import Scene
from sensio_lib.sensor import Sensor, SensorKind
from sensio_lib.socket_manager import SocketManager
from sensio_lib.thermostat import Thermostat

logger = logging.getLogger(__name__)

StatefulDevice = Relay | Dimmer | Thermostat | Sensor


class Hub:
    """Local controller for a Sensio smart house system.

    Manages the socket connection to the physical controller and provides
    access to devices and scenes. Device data is supplied via connect(),
    typically from cached data originally fetched through SensioApi.

    On connect, the hub starts a background listener. The first message
    from the hub is expected to be a <connect> XML tag identifying the
    hub. Subsequent messages are RSN state updates dispatched to
    registered devices.
    """

    def __init__(self, server_address: str) -> None:
        self._socket_manager = SocketManager(server_address)
        self._zones: dict[str, str] = {}
        self._lights: list[Light] = []
        self._switches: list[Relay] = []
        self._dimmers: list[Dimmer] = []
        self._thermostats: list[Thermostat] = []
        self._sensors: list[Sensor] = []
        self._scenes: list[Scene] = []
        self._device_registry: dict[int, StatefulDevice] = {}
        self._binary_status_names: set[str] = set()
        self._hub_identity: HubIdentity | None = None
        self._state_callback: Callable[[StatefulDevice], None] | None = None
        self._input_callback: Callable[[InputEvent], None] | None = None
        self._identity_ready: asyncio.Event | None = None

    @property
    def hub_identity(self) -> HubIdentity | None:
        """Return the hub identity read on connect, or None."""
        return self._hub_identity

    def set_state_callback(
        self, callback: Callable[[StatefulDevice], None]
    ) -> None:
        """Set the callback invoked when any registered device's state changes.

        Home Assistant uses this to trigger entity state refreshes.
        """
        self._state_callback = callback

    def set_input_callback(
        self, callback: Callable[[InputEvent], None]
    ) -> None:
        """Set the callback invoked when a live type-11 input event arrives."""
        self._input_callback = callback

    async def validate_connection(self) -> HubIdentity:
        """Connect, wait for the hub identity, then disconnect.

        For use in Home Assistant config flow to verify the IP
        points to a real Sensio hub before saving the entry.

        Returns:
            HubIdentity with serial, firmware, etc.

        Raises:
            SensioConnectionError: If the connection fails or the hub
                does not send a valid Sensio connect tag.
        """
        try:
            self._hub_identity = None
            self._identity_ready = asyncio.Event()
            await self._socket_manager.connect()
            await self._socket_manager.start_listener(
                self._handle_message, auto_reconnect=False
            )

            # Wait for the listener to process the first message (hub identity).
            try:
                await asyncio.wait_for(self._identity_ready.wait(), timeout=10.0)
            except asyncio.TimeoutError as err:
                raise SensioConnectionError(
                    "Hub did not send identity within timeout"
                ) from err

            if self._hub_identity is None:
                raise SensioConnectionError(
                    "Hub did not send a valid Sensio identity"
                )

            return self._hub_identity
        finally:
            await self._socket_manager.close()

    async def connect(self, functions_data: dict) -> None:
        """Parse device data and connect to the local controller.

        This method:
        1. Parses functions data into device and scene objects and builds
           the internal RSN address registry.
        2. Connects the TCP socket to the hub.
        3. Starts the background listener. The first message is expected
           to be the hub identity XML.

        Args:
            functions_data: Functions JSON dict as returned by
                SensioApi.get_devices(). Can be cached and replayed.
        """
        self._parse_devices(functions_data)
        self._hub_identity = None
        self._identity_ready = asyncio.Event()
        await self._socket_manager.connect()
        await self._socket_manager.start_listener(self._handle_message)

        # Wait for the listener to process the hub identity.
        try:
            await asyncio.wait_for(self._identity_ready.wait(), timeout=10.0)
        except asyncio.TimeoutError as err:
            raise SensioConnectionError(
                "Hub did not send identity within timeout"
            ) from err

        if self._hub_identity is None:
            raise SensioConnectionError(
                "Hub did not send a valid Sensio identity"
            )

        logger.info(
            "Connected to Sensio hub: serial=%s, firmware=%s",
            self._hub_identity.serial,
            self._hub_identity.firmware,
        )
        logger.info(
            "Discovered %d relay lights, %d switches, %d dimmers, %d thermostats, %d sensors with RSN state tracking",
            len(self._lights),
            len(self._switches),
            len(self._dimmers),
            len(self._thermostats),
            len(self._sensors)
        )
        for addr, device in self._device_registry.items():
            logger.info("  %s addr=%d -> %s", type(device).__name__, addr, device.name)

    async def query_state(self) -> None:
        """Query the hub for the current state of all stateful devices."""
        for device in (*self._lights, *self._dimmers, *self._thermostats, *self._switches, *self._sensors):
            await device.query_state()

    def get_zones(self) -> dict[str, str]:
        """Return all discovered zones as a mapping of zone_id to zone_name."""
        return dict(self._zones)

    def get_lights(self) -> list[Light]:
        """Return all discovered relay lights."""
        return list(self._lights)

    def get_switches(self) -> list[Relay]:
        """Return all discovered non-lighting output switches."""
        return list(self._switches)

    def get_dimmers(self) -> list[Dimmer]:
        """Return all discovered dimmers."""
        return list(self._dimmers)

    def get_thermostats(self) -> list[Thermostat]:
        """Return all discovered thermostats."""
        return list(self._thermostats)

    def get_sensors(self) -> list[Sensor]:
        """Return all discovered standalone analogue and energy sensors."""
        return list(self._sensors)

    def get_scenes(self) -> list[Scene]:
        """Return all discovered scenes."""
        return list(self._scenes)

    def _handle_message(self, raw: str) -> None:
        """Dispatch an incoming hub message.

        This is the callback passed to the socket listener. The first
        message is expected to be the hub identity XML. All subsequent
        messages are parsed as RSN and dispatched to registered devices.
        """
        # First message (or first message after reconnect): parse as hub identity.
        if self._hub_identity is None or raw.lstrip().startswith("<connect"):
            try:
                self._hub_identity = parse_hub_identity(raw)
                logger.debug("Parsed hub identity: serial=%s", self._hub_identity.serial)
            except SensioConnectionError:
                logger.error("Hub did not send valid identity on connect")
            if self._identity_ready is not None:
                self._identity_ready.set()
            return

        # Normal RSN dispatch.
        message = parse_rsn_message(raw)
        if message is None:
            logger.debug("Non-RSN message (skipped): %.80s", raw)
            return

        logger.debug(
            "%s: addr=%d name=%s type=%d flag=%d field_a=%.1f field_b=%.1f",
            "SSN" if message.is_snapshot else "RSN",
            message.address,
            message.name,
            message.type_code,
            message.flag,
            message.field_a,
            message.field_b,
        )

        # Look up device by address (relays).
        device = self._device_registry.get(message.address)
        if device is None:
            input_event = parse_input_event(message, self._binary_status_names)
            if input_event is not None:
                if self._input_callback is not None:
                    self._input_callback(input_event)
                return
            logger.debug(
                "RSN addr=%d name=%s not in registry (ignored)",
                message.address, message.name,
            )
            return

        changed = device.update_from_rsn(message)
        if changed:
            logger.info(
                "Device updated: %s -> %s",
                device.name, device.state.value,
            )
            if self._state_callback is not None:
                self._state_callback(device)
        else:
            logger.debug("RSN matched %s but state unchanged", device.name)

    def _parse_devices(self, functions_data: dict) -> None:
        """Parse the functions JSON into devices and scenes."""
        functions = functions_data.get("functions", [])

        self._zones = self._parse_zones(functions)
        self._lights = self._parse_lights(functions)
        self._dimmers = self._parse_dimmers(functions)
        self._thermostats = self._parse_thermostats(functions)
        self._switches = self._parse_switches(functions)
        self._sensors = self._parse_sensors(functions)
        self._scenes = self._parse_scenes(functions)
        self._binary_status_names = extract_binary_status_names(functions)

    @staticmethod
    def _parse_zones(functions: list[dict]) -> dict[str, str]:
        """Parse zone names from memLightRoomCurSc, HeatMode, Thermostat, and HpActSc entries."""
        zones: dict[str, str] = {}
        for func in functions:
            if func.get("subType") != "memLightRoomCurSc":
                continue
            zone_id = func.get("zoneId")
            display_name = func.get("displayName") or ""
            if zone_id and display_name:
                zones[zone_id] = display_name.removesuffix(" Light Scene").strip()

        # Fallback for heating-only / heat-pump zones that have no memLightRoomCurSc.
        for func in functions:
            sub_type = func.get("subType")
            zone_id = func.get("zoneId")
            display_name = func.get("displayName") or ""
            if not zone_id or not display_name or zone_id in zones:
                continue
            if sub_type == "HeatMode":
                zones[zone_id] = display_name.removesuffix(" Zone Heat Mode").strip()
            elif sub_type == "Thermostat":
                zones[zone_id] = display_name.removesuffix(" Thermostat").strip()
            elif sub_type == "HpActSc":
                zones[zone_id] = display_name.removesuffix(" HP Cur Scene").strip()

        return zones

    def _parse_lights(self, functions: list[dict]) -> list[Light]:
        """Parse individual lights, dimmers, and room-level light controls.

        Builds a registry for RSN state dispatch:
        - _device_registry: maps relay addresses to Light objects (relays)
        """
        lights: list[Light] = []
        self._device_registry = {}

        # --- Individual relay lights (subGroupId > 0) ---
        # Group by subGroupId to pair on/off addresses and find relay address.
        groups: dict[int, dict] = {}
        for func in functions:
            sub_type = func["subType"]
            sub_group_id = func["subGroupId"]

            if sub_group_id == 0:
                continue

            if sub_type in ("light_on", "light_off"):
                if sub_group_id not in groups:
                    groups[sub_group_id] = {
                        "name": func["displayName"],
                        "zone_id": func["zoneId"],
                        "on_address": None,
                        "off_address": None,
                        "relay_address": None,
                    }

                if sub_type == "light_on":
                    groups[sub_group_id]["on_address"] = func["address"]
                elif sub_type == "light_off":
                    groups[sub_group_id]["off_address"] = func["address"]

            elif sub_type == "light_relay" and sub_group_id in groups:
                groups[sub_group_id]["relay_address"] = func["address"]

        # Second pass: pick up light_relay entries for groups that were
        # created before the relay entry was encountered.
        for func in functions:
            if func["subType"] == "light_relay" and func["subGroupId"] in groups:
                groups[func["subGroupId"]]["relay_address"] = func["address"]

        for sub_group_id, info in groups.items():
            if info["on_address"] is not None and info["off_address"] is not None:
                zone_id = info["zone_id"]
                light = Light(
                    unique_id=str(sub_group_id),
                    name=info["name"],
                    zone_id=zone_id,
                    on_address=info["on_address"],
                    off_address=info["off_address"],
                    socket_manager=self._socket_manager,
                    relay_address=info["relay_address"],
                    zone_name=self._zones.get(zone_id),
                )
                lights.append(light)

                # Register the relay address for RSN state dispatch.
                if info["relay_address"] is not None:
                    self._device_registry[info["relay_address"]] = light



        return lights

    def _parse_switches(self, functions: list[dict]) -> list[Relay]:
        """Discover switches only for unambiguous on/off/status triplets."""
        required = {"outputOn", "outputOff", "outputStatus"}
        groups: dict[tuple[str, int], dict[str, dict]] = {}
        ambiguous: set[tuple[str, int]] = set()
        for func in functions:
            subtype = func.get("subType")
            zone_id = func.get("zoneId")
            subgroup = func.get("subGroupId")
            address = func.get("address")
            if (
                subtype not in required
                or not zone_id
                or type(subgroup) is not int
                or subgroup <= 0
                or type(address) is not int
                or address <= 0
            ):
                continue
            key = (zone_id, subgroup)
            group = groups.setdefault(key, {})
            if subtype in group and group[subtype]["address"] != address:
                ambiguous.add(key)
            group[subtype] = func

        switches: list[Relay] = []
        for (zone_id, subgroup), group in groups.items():
            if (zone_id, subgroup) in ambiguous or group.keys() != required:
                continue
            on = group["outputOn"]
            off = group["outputOff"]
            status = group["outputStatus"]
            status_address = status["address"]
            if (
                len({on["address"], off["address"], status_address}) != 3
                or status_address in self._device_registry
            ):
                continue
            switch = Relay(
                unique_id=f"output_{zone_id}_{subgroup}",
                name=on.get("displayName") or status.get("displayName") or f"Output {subgroup}",
                zone_id=zone_id,
                on_address=on["address"],
                off_address=off["address"],
                socket_manager=self._socket_manager,
                relay_address=status_address,
                zone_name=self._zones.get(zone_id),
            )
            switches.append(switch)
            self._device_registry[status_address] = switch
        return switches

    def _parse_dimmers(self, functions: list[dict]) -> list[Dimmer]:
        """Parse dimmer devices from functions data.

        Groups entries by subGroupId and collects dim_set (trigger address)
        and dim_value (value address). The dim_value address is registered
        in the device registry for RSN type 23 state dispatch — the hub
        broadcasts brightness updates on this address.
        """
        groups: dict[int, dict] = {}

        for func in functions:
            sub_type = func["subType"]
            sub_group_id = func["subGroupId"]

            if sub_group_id == 0:
                continue

            if sub_type in ("dim_set", "dim_value"):
                if sub_group_id not in groups:
                    groups[sub_group_id] = {
                        "name": func["displayName"],
                        "zone_id": func["zoneId"],
                        "set_address": None,
                        "value_address": None,
                    }

                if sub_type == "dim_set":
                    groups[sub_group_id]["set_address"] = func["address"]
                elif sub_type == "dim_value":
                    groups[sub_group_id]["value_address"] = func["address"]

        dimmers: list[Dimmer] = []
        for sub_group_id, info in groups.items():
            if info["set_address"] is not None and info["value_address"] is not None:
                zone_id = info["zone_id"]
                dimmer = Dimmer(
                    unique_id=str(sub_group_id),
                    name=info["name"],
                    zone_id=zone_id,
                    set_address=info["set_address"],
                    value_address=info["value_address"],
                    socket_manager=self._socket_manager,
                    zone_name=self._zones.get(zone_id),
                )
                dimmers.append(dimmer)

                # Register the dim_value address for RSN type 23 state dispatch.
                self._device_registry[info["value_address"]] = dimmer

        return dimmers

    @staticmethod
    def _parse_temp_bounds(properties: str) -> tuple[float, float]:
        """Parse 'min|max' temperature bounds from Thermostat properties string."""
        if properties and "|" in properties:
            parts = properties.split("|", 1)
            try:
                return float(parts[0]), float(parts[1])
            except ValueError:
                pass
        return 5.0, 35.0

    def _parse_thermostats(self, functions: list[dict]) -> list[Thermostat]:
        """Parse heated floor thermostats from functions data.

        Groups heating functions by zoneId and collects Thermostat (TH_),
        ThermSc (M_<Name>_Sc), ThermCur (M_<Name>_Cur), SetHeat (B_<Name>_Set),
        HeatRelay (R_<Name>), ErrorMode (M_<Name>_Error), LastHourHeating
        (M_<Name>LastHourHeating), and humidity sensor (analougeStatus /
        NotShow_analougeStatus with properties == "%") addresses.
        """
        groups: dict[str, dict] = {}
        thermostat_subtypes = {
            "Thermostat",
            "ThermSc",
            "ThermCur",
            "SetHeat",
            "HeatRelay",
            "ErrorMode",
            "LastHourHeating",
            "analougeStatus",
            "NotShow_analougeStatus",
        }

        for func in functions:
            sub_type = func.get("subType")
            if sub_type not in thermostat_subtypes:
                continue

            if (
                sub_type in ("analougeStatus", "NotShow_analougeStatus")
                and func.get("properties") != "%"
            ):
                continue

            zone_id = func.get("zoneId")
            if not zone_id:
                continue

            if zone_id not in groups:
                groups[zone_id] = {
                    "name": None,
                    "zone_id": zone_id,
                    "thermostat_address": None,
                    "therm_sc_address": None,
                    "therm_cur_address": None,
                    "set_heat_address": None,
                    "relay_address": None,
                    "error_mode_address": None,
                    "last_hour_heating_address": None,
                    "humidity_address": None,
                    "min_temp": 5.0,
                    "max_temp": 35.0,
                }

            if sub_type == "Thermostat":
                groups[zone_id]["name"] = func.get("displayName")
                groups[zone_id]["thermostat_address"] = func.get("address")
                min_t, max_t = self._parse_temp_bounds(func.get("properties") or "")
                groups[zone_id]["min_temp"] = min_t
                groups[zone_id]["max_temp"] = max_t
            elif sub_type == "ThermSc":
                groups[zone_id]["therm_sc_address"] = func.get("address")
            elif sub_type == "ThermCur":
                groups[zone_id]["therm_cur_address"] = func.get("address")
            elif sub_type == "SetHeat":
                groups[zone_id]["set_heat_address"] = func.get("address")
            elif sub_type == "HeatRelay":
                groups[zone_id]["relay_address"] = func.get("address")
            elif sub_type == "ErrorMode":
                groups[zone_id]["error_mode_address"] = func.get("address")
            elif sub_type == "LastHourHeating":
                groups[zone_id]["last_hour_heating_address"] = func.get("address")
            elif sub_type in ("analougeStatus", "NotShow_analougeStatus"):
                groups[zone_id]["humidity_address"] = func.get("address")

        thermostats: list[Thermostat] = []
        for zone_id, info in groups.items():
            if (
                info["thermostat_address"] is not None
                and info["therm_sc_address"] is not None
                and info["set_heat_address"] is not None
            ):
                thermostat = Thermostat(
                    unique_id=str(info["thermostat_address"]),
                    name=info["name"] or "Thermostat",
                    zone_id=zone_id,
                    thermostat_address=info["thermostat_address"],
                    therm_sc_address=info["therm_sc_address"],
                    set_heat_address=info["set_heat_address"],
                    therm_cur_address=info["therm_cur_address"],
                    relay_address=info["relay_address"],
                    error_mode_address=info["error_mode_address"],
                    last_hour_heating_address=info["last_hour_heating_address"],
                    humidity_address=info["humidity_address"],
                    min_temp=info["min_temp"],
                    max_temp=info["max_temp"],
                    socket_manager=self._socket_manager,
                    zone_name=self._zones.get(zone_id),
                )
                thermostats.append(thermostat)

                self._device_registry[info["thermostat_address"]] = thermostat
                self._device_registry[info["therm_sc_address"]] = thermostat
                if info["therm_cur_address"] is not None:
                    self._device_registry[info["therm_cur_address"]] = thermostat
                if info["relay_address"] is not None:
                    self._device_registry[info["relay_address"]] = thermostat
                if info["error_mode_address"] is not None:
                    self._device_registry[info["error_mode_address"]] = thermostat
                if info["last_hour_heating_address"] is not None:
                    self._device_registry[info["last_hour_heating_address"]] = thermostat
                if info["humidity_address"] is not None:
                    self._device_registry[info["humidity_address"]] = thermostat

        return thermostats

    def _parse_sensors(self, functions: list[dict]) -> list[Sensor]:
        """Parse standalone analogue sensors (CEMU power/energy/current, temp, humidity)
        and whole-house Smart Meter functions from functions data.

        Skips any addresses already registered (e.g. thermostat humidity sensors).
        """
        analogue_unit_map: dict[str, tuple[SensorKind, str]] = {
            "watt": (SensorKind.POWER, "W"),
            "w": (SensorKind.POWER, "W"),
            "kwh": (SensorKind.ENERGY, "kWh"),
            "a": (SensorKind.CURRENT, "A"),
            "ºc": (SensorKind.TEMPERATURE, "°C"),
            "°c": (SensorKind.TEMPERATURE, "°C"),
            "%": (SensorKind.HUMIDITY, "%"),
        }
        has_meter_counter = any(
            func.get("subType") == "MeterCounter" for func in functions
        )
        sensors: list[Sensor] = []

        for func in functions:
            address = func.get("address")
            if address is None or address in self._device_registry:
                continue

            sub_type = func.get("subType")
            zone_id = func.get("zoneId") or ""
            raw_display = (func.get("displayName") or "").strip()
            internal_name = (func.get("name") or "").strip()

            kind: SensorKind | None = None
            unit: str | None = None
            name = raw_display or internal_name or f"Sensor {address}"

            if sub_type in ("analougeStatus", "NotShow_analougeStatus"):
                prop_key = (func.get("properties") or "").strip().lower()
                if prop_key in analogue_unit_map:
                    kind, unit = analogue_unit_map[prop_key]
            elif sub_type == "MeterCounter":
                kind, unit = SensorKind.ENERGY, "kWh"
                if raw_display in ("", "Meter counter"):
                    name = "Smart Meter Energy"
            elif sub_type == "MeterReader" and (
                has_meter_counter or "smartmeter" in internal_name.lower()
            ):
                kind, unit = SensorKind.POWER, "W"
                if raw_display in ("", "Meter value"):
                    name = "Smart Meter Power"

            if kind is None:
                continue

            sensor = Sensor(
                unique_id=str(address),
                name=name,
                zone_id=zone_id,
                address=address,
                kind=kind,
                unit=unit,
                socket_manager=self._socket_manager,
                zone_name=self._zones.get(zone_id),
            )
            sensors.append(sensor)
            self._device_registry[address] = sensor

        return sensors

    def _parse_scenes(self, functions: list[dict]) -> list[Scene]:
        """Parse house-level and custom scene functions into Scene objects."""
        house_scene_sub_types = {
            "house_in": "Home",
            "house_away": "Away",
            "house_night": "Night",
            "house_vacation": "Vacation",
        }
        scenes: list[Scene] = []

        for func in functions:
            sub_type = func.get("subType")
            zone_id = func.get("zoneId") or ""
            address = func.get("address")
            if address is None:
                continue

            if sub_type in house_scene_sub_types:
                # House-level scene: e.g. house_in -> "House Home"
                display_name = f"House {house_scene_sub_types[sub_type]}"
            elif sub_type == "CustomScene":
                display_name = (
                    (func.get("displayName") or "").strip()
                    or (func.get("name") or "").strip()
                    or f"Custom Scene {address}"
                )
            else:
                continue

            scenes.append(
                Scene(
                    unique_id=f"{zone_id}_{address}",
                    name=display_name,
                    zone_id=zone_id,
                    address=address,
                    socket_manager=self._socket_manager,
                    zone_name=self._zones.get(zone_id),
                )
            )

        return scenes

    @staticmethod
    def _extract_room_name(internal_name: str) -> str:
        """Extract a room name from the Sensio internal naming convention.

        Examples:
            "B_LightStue_ON"    -> "Stue"
            "B_LightKontor_OFF" -> "Kontor"
            "B_LightStue_Sc1"   -> "Stue"
        """
        parts = internal_name.split("_")
        # Typically: B_Light<Room>_<Suffix> or B_Light<Room>_<Suffix>
        for part in parts:
            if part.startswith("Light") and len(part) > 5:
                return part[5:]  # Strip "Light" prefix
        # Fallback: return the middle part
        if len(parts) >= 3:
            return parts[1]
        return internal_name

    async def close(self) -> None:
        """Close the socket connection and clean up resources."""
        await self._socket_manager.close()

    async def __aenter__(self) -> Hub:
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self.close()