"""Presentation labels for p45 properties; enum labels come from its firmware preset."""

from collections.abc import Mapping
from pathlib import Path

import msgspec

from devices.xiaomi.fan_p45.device import PRESET


class PropertyId(msgspec.Struct, frozen=True, order=True, kw_only=True):
    service: int
    property: int

    def __str__(self) -> str:
        return f"{self.service}.{self.property}"


class Presentation(msgspec.Struct, frozen=True):
    name: str
    unit: str = ""
    values: Mapping[str, str] | None = None

    def display(self, value: str) -> str:
        return (self.values or {}).get(value, value + self.unit)


ON_OFF: Mapping[str, str] = {"true": "On", "false": "Off"}
P45_PROPERTIES: Mapping[PropertyId, Presentation] = {
    PropertyId(service=2, property=1): Presentation("Power", values=ON_OFF),
    PropertyId(service=2, property=2): Presentation("Fault", values={"0": "None reported"}),
    PropertyId(service=2, property=3): Presentation("Mode"),
    PropertyId(service=2, property=4): Presentation("Natural profile"),
    PropertyId(service=2, property=5): Presentation("Speed", unit="%"),
    PropertyId(service=2, property=6): Presentation("Oscillation", values=ON_OFF),
    PropertyId(service=2, property=7): Presentation("Swing angle", unit="°"),
    PropertyId(service=5, property=1): Presentation("Indicator", values=ON_OFF),
    PropertyId(service=7, property=1): Presentation("Beeper", values=ON_OFF),
    PropertyId(service=11, property=1): Presentation(
        "Child lock", values={"true": "Locked", "false": "Unlocked"}
    ),
    PropertyId(service=12, property=1): Presentation(
        "Delay preset", values={"true": "Enabled", "false": "Disabled"}
    ),
    PropertyId(service=12, property=2): Presentation("Timer", unit=" min"),
    PropertyId(service=12, property=3): Presentation("Time remaining", unit=" min"),
}


class ChannelMapping(msgspec.Struct):
    property_id: PropertyId
    minimum: int
    maximum: int


def presentations(preset: Path = PRESET) -> dict[PropertyId, Presentation]:
    """Read the preset's integer channel mappings and enum labels, without executing it."""
    properties = dict(P45_PROPERTIES)
    channels: dict[int, ChannelMapping] = {}
    for line in preset.read_text().splitlines():
        words = line.split()
        if not words or words[0].startswith("//"):
            continue
        if words[0] == "miotMap" and len(words) in (8, 9) and words[4] == "int":
            channels[int(words[3])] = ChannelMapping(
                PropertyId(service=int(words[1]), property=int(words[2])),
                minimum=int(words[5]),
                maximum=int(words[6]),
            )
        elif words[0] == "miotFanEnum":
            if len(words) < 4:
                raise ValueError("Incomplete fan enum in the p45 preset")
            mapping = channels.get(int(words[2]))
            if mapping is None or len(words[3:]) != mapping.maximum - mapping.minimum + 1:
                raise ValueError("Fan enum does not match its channel mapping")
            info = properties.get(mapping.property_id, Presentation(str(mapping.property_id)))
            labels = {
                str(value): label.replace("_", " ")
                for value, label in enumerate(words[3:], start=mapping.minimum)
            }
            properties[mapping.property_id] = msgspec.structs.replace(info, values=labels)
    return properties
