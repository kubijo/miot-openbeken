"""Reject lost, replayed, speculative, or reordered speed changes in lab evidence."""

import shlex

import msgspec
from openbeken.network import Message
from renode.trace import Exchange


class SpeedConfirmation(msgspec.Struct):
    speed: int
    monotonic_ns: int


class SpeedPublication(msgspec.Struct):
    speed: int


def automatic_speed_readback(records: list[Exchange], speed: int) -> bool:
    """Wait for a write's next-poll readback, rejecting delayed or missing replies."""
    write = next(
        (
            index
            for index, record in enumerate(records)
            if record.sent == f"down set_properties 2 5 {speed}"
        ),
        None,
    )
    if write is None:
        return False
    reading = False
    for record in records[write + 1 :]:
        if record.received == "get_down":
            if reading:
                raise AssertionError(
                    f"Speed {speed} readback did not complete before the next poll"
                )
            if record.sent != "down get_properties 2 5":
                raise AssertionError(f"Speed {speed} was not followed by an immediate readback")
            reading = True
        elif reading and record.received.startswith("result "):
            if record.received != f"result 2 5 0 {speed}" or record.sent != "ok":
                raise AssertionError(
                    f"Speed {speed} readback was not accepted with the expected value"
                )
            return True
    return False


def speed_confirmations(records: list[Exchange]) -> list[SpeedConfirmation]:
    confirmed: list[SpeedConfirmation] = []
    reading = False
    for record in records:
        if record.received == "get_down":
            reading = record.sent == "down get_properties 2 5"
        if record.sent != "ok":
            continue
        words = shlex.split(record.received)
        value: str | None = None
        if reading and len(words) == 5 and words[:4] == ["result", "2", "5", "0"]:
            value = words[4]
            reading = False
        elif words and words[0] == "properties_changed" and (len(words) - 1) % 3 == 0:
            for index in range(1, len(words), 3):
                if words[index : index + 2] == ["2", "5"]:
                    value = words[index + 2]
        if value is not None:
            if record.monotonic_ns <= 0:
                raise AssertionError("Speed confirmation has no host timestamp")
            confirmed.append(SpeedConfirmation(int(value), record.monotonic_ns))
    return confirmed


def assert_speed_order(
    records: list[Exchange], messages: list[Message], initial: int, expected: list[int]
) -> None:
    """Use distinct requested values so stale publications cannot look like a later change."""
    if not expected or len({initial, *expected}) != len(expected) + 1:
        raise ValueError("Ordering evidence requires distinct initial and requested speeds")
    writes = [
        record.sent for record in records if record.sent.startswith("down set_properties 2 5 ")
    ]
    if writes != [f"down set_properties 2 5 {speed}" for speed in expected]:
        raise AssertionError(f"Speed writes were lost, reordered, or replayed: {writes}")
    boundaries = [
        index
        for index, record in enumerate(records)
        if record.sent.startswith("down set_properties 2 5 ")
    ] + [len(records)]
    for index, speed in enumerate(expected):
        transaction = records[boundaries[index] : boundaries[index + 1]]
        if not automatic_speed_readback(transaction, speed):
            raise AssertionError(f"Speed {speed} lacks independent post-write readback")

    history = [SpeedConfirmation(initial, 0)]
    for confirmation in speed_confirmations(records):
        if confirmation.speed != history[-1].speed:
            history.append(confirmation)
    if [item.speed for item in history] != [initial, *expected]:
        raise AssertionError(f"MCU speed changes differ from the requested order: {history}")
    position = 0
    published = False
    for message in messages:
        if message.topic != "miot-lab/miot/fan/get" or message.retained:
            continue
        speed = msgspec.json.decode(message.payload, type=SpeedPublication).speed
        matching = [index for index, item in enumerate(history) if item.speed == speed]
        if not matching or message.monotonic_ns <= 0:
            raise AssertionError(f"MQTT reported an unconfirmed speed: {speed}")
        index = matching[0]
        if index < position or message.monotonic_ns < history[index].monotonic_ns:
            raise AssertionError(f"MQTT speed regressed or preceded MCU confirmation: {speed}")
        position = index
        published = True
    if not published or position != len(history) - 1:
        raise AssertionError("MQTT did not publish the final confirmed speed")


def assert_speed_burst(
    records: list[Exchange], messages: list[Message], initial: int, requested: list[int]
) -> list[int]:
    """A rapid slider burst may leave one in-flight speed followed by the latest value."""
    if len(requested) < 3 or len({initial, *requested}) != len(requested) + 1:
        raise ValueError("Burst evidence requires at least three distinct requested speeds")
    sent = [
        int(record.sent.removeprefix("down set_properties 2 5 "))
        for record in records
        if record.sent.startswith("down set_properties 2 5 ")
    ]
    if not 1 <= len(sent) <= 2 or sent[-1] != requested[-1]:
        raise AssertionError(f"Speed burst did not coalesce to the latest value: {sent}")
    if any(speed not in requested for speed in sent):
        raise AssertionError(f"Speed burst delivered an unrequested value: {sent}")
    assert_speed_order(records, messages, initial, sent)
    return sent
