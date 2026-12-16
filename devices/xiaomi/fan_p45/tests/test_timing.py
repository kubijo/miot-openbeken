"""Latency evidence must come from fresh confirmed state, never a write acknowledgment."""

from pathlib import Path

import msgspec
import pytest
from checks import observed_network
from openbeken.network import Message
from renode.trace import Exchange
from timing import Measurement, correlate

from devices.xiaomi.fan_p45.renode.properties import PropertyId
from devices.xiaomi.fan_p45.renode.stimulus import NetworkObservation

SPEED = PropertyId(service=2, property=5)


def records() -> list[Exchange]:
    return [
        Exchange(100, "get_down", "down set_properties 2 5 37", 110),
        Exchange(150, "result 2 5 0", "ok", 120),
        Exchange(200, "properties_changed 2 1 true 2 5 37", "ok", 130),
    ]


def messages() -> list[Message]:
    return [Message("miot-lab/miot/fan/get", b"37", retained=False, sequence=1, monotonic_ns=140)]


def measure(
    events: list[Exchange], publications: list[Message], *, command: bool = True
) -> Measurement:
    def matches(payload: bytes) -> bool:
        return payload == b"37"

    return correlate(
        "Speed",
        100,
        events,
        publications,
        150,
        SPEED,
        "37",
        matches,
        command_required=command,
    )


def test_notification_follows_command_and_precedes_publication() -> None:
    result = measure(records(), messages())
    assert result.confirmation.monotonic_ns == 130
    assert result.publication.monotonic_ns == 140


def test_correlated_readback_can_confirm_a_command() -> None:
    events = [
        *records()[:2],
        Exchange(200, "get_down", "down get_properties 2 5", 125),
        Exchange(250, "result 2 5 0 37", "ok", 130),
    ]
    assert measure(events, messages()).confirmation == events[-1]
    with pytest.raises(AssertionError, match="confirmation"):
        measure(events, messages(), command=False)


@pytest.mark.parametrize(
    "case",
    [
        "ack-only",
        "wrong-value",
        "rejected",
        "stale",
        "unclocked",
        "no-command",
        "uncorrelated-read",
    ],
)
def test_invalid_confirmation_is_not_timing_evidence(case: str) -> None:
    events = records()
    if case == "ack-only":
        events.pop()
    elif case == "wrong-value":
        events[-1].received = "properties_changed 2 5 38"
    elif case == "rejected":
        events[-1].sent = "error"
    elif case in ("stale", "unclocked"):
        events[-1].monotonic_ns = 99 if case == "stale" else 0
    elif case == "no-command":
        events.pop(0)
    else:
        events[-1].received = "result 2 5 0 37"
    with pytest.raises(AssertionError, match="confirmation"):
        measure(events, messages())


@pytest.mark.parametrize("case", ["retained", "stale", "speculative", "wrong-topic", "wrong-value"])
def test_invalid_publication_is_not_timing_evidence(case: str) -> None:
    publications = messages()
    if case == "retained":
        publications[0].retained = True
    elif case in ("stale", "speculative"):
        publications[0].monotonic_ns = 99 if case == "stale" else 125
    elif case == "wrong-topic":
        publications[0].topic = "cmnd/miot-lab/miotSet"
    else:
        publications[0].payload = b"38"
    with pytest.raises(AssertionError):
        measure(records(), publications)


def test_mqtt_and_browser_receipt_order_is_not_causal() -> None:
    publications = messages()
    publications[0].monotonic_ns = 160
    assert measure(records(), publications).publication.monotonic_ns == 160


def test_network_evidence_requires_a_fresh_announcement(tmp_path: Path) -> None:
    path = tmp_path / "network-events.jsonl"
    query = NetworkObservation("cloud", 101, 102, 200, "query")
    path.write_bytes(msgspec.json.encode(query) + b"\n")
    assert not observed_network(tmp_path, "cloud", 100)
    assert observed_network(tmp_path, "cloud", 100, announcement=False)
    announcement = NetworkObservation("cloud", 110, 111, 400, "announcement")
    with path.open("ab") as output:
        _ = output.write(msgspec.json.encode(announcement) + b"\n")
    assert observed_network(tmp_path, "cloud", 100)
    assert not observed_network(tmp_path, "cloud", 110)
    assert not observed_network(tmp_path, "local", 100)
