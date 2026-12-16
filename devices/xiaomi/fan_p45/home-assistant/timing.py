"""Correlate fresh MCU confirmations and MQTT observations on the host clock."""

import shlex
from collections.abc import Callable

import msgspec
from openbeken.network import Message
from renode.trace import Exchange

from devices.xiaomi.fan_p45.renode.properties import PropertyId


class Measurement(msgspec.Struct):
    name: str
    trigger_ns: int
    command: Exchange | None
    confirmation: Exchange
    publication: Message
    rendered_ns: int

    def elapsed_ms(self, observed_ns: int) -> float:
        return (observed_ns - self.trigger_ns) / 1_000_000


def notification_matches(record: Exchange, key: PropertyId, value: str) -> bool:
    if record.sent != "ok":
        return False
    try:
        words = shlex.split(record.received)
    except ValueError:
        return False
    if not words or words[0] != "properties_changed" or (len(words) - 1) % 3:
        return False
    return any(
        words[index : index + 3] == [str(key.service), str(key.property), value]
        for index in range(1, len(words), 3)
    )


def correlate(
    name: str,
    trigger_ns: int,
    records: list[Exchange],
    messages: list[Message],
    rendered_ns: int,
    key: PropertyId,
    value: str,
    publication_matches: Callable[[bytes], bool],
    *,
    command_required: bool,
) -> Measurement:
    if trigger_ns <= 0 or rendered_ns < trigger_ns:
        raise ValueError("Measurement requires ordered host monotonic timestamps")
    fresh = [item for item in records if item.monotonic_ns >= trigger_ns]
    command: Exchange | None = None
    confirmation: Exchange | None = None
    reading = False
    for item in fresh:
        if item.sent == f"down set_properties {key.service} {key.property} {value}":
            command = item
        if command_required and command is None:
            continue
        if notification_matches(item, key, value):
            confirmation = item
            break
        if command_required:
            if item.sent == f"down get_properties {key.service} {key.property}":
                reading = True
            elif item.received == "get_down":
                reading = False
            if (
                reading
                and item.received == f"result {key.service} {key.property} 0 {value}"
                and item.sent == "ok"
            ):
                confirmation = item
                break
    if confirmation is None:
        raise AssertionError(f"{name}: no fresh, acknowledged MCU confirmation")
    publications = [
        item
        for item in messages
        if item.monotonic_ns >= trigger_ns
        and item.topic == "miot-lab/miot/fan/get"
        and not item.retained
        and publication_matches(item.payload)
    ]
    if not publications:
        raise AssertionError(f"{name}: no fresh MQTT state publication")
    publication = min(publications, key=lambda item: item.monotonic_ns)
    if publication.monotonic_ns < confirmation.monotonic_ns:
        raise AssertionError(f"{name}: MQTT state preceded MCU confirmation")
    if rendered_ns < confirmation.monotonic_ns:
        raise AssertionError(f"{name}: dashboard changed before MCU confirmation")
    # MQTT and Chromium are independent observers; their receipt order may differ.
    return Measurement(name, trigger_ns, command, confirmation, publication, rendered_ns)
