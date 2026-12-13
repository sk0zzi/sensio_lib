"""Light device for Sensio on/off lighting control."""

from sensio_lib.relay import Relay, RelayState as LightState

__all__ = ["Light", "LightState"]


class Light(Relay):
    """Represent an on/off lighting relay."""
