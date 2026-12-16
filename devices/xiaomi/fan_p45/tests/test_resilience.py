"""Adversarial traces must not pass the HA burst and pending-write outage checks."""

from pathlib import Path

import gate
import msgspec
import pytest
from common import write_json
from gate import GateEvent, hold_write
from openbeken.network import Message
from ordering import assert_speed_burst, assert_speed_order, automatic_speed_readback
from renode.trace import Exchange


def records() -> list[Exchange]:
    result: list[Exchange] = []
    for speed, timestamp in ((13, 10), (88, 20)):
        result.extend(
            [
                Exchange(0, "get_down", f"down set_properties 2 5 {speed}", timestamp),
                Exchange(0, "result 2 5 0", "ok", timestamp + 1),
                Exchange(0, f"properties_changed 2 1 true 2 5 {speed}", "ok", timestamp + 2),
                Exchange(0, "get_down", "down get_properties 2 5", timestamp + 3),
                Exchange(0, f"result 2 5 0 {speed}", "ok", timestamp + 4),
            ]
        )
    return result


def publication(speed: int, timestamp: int, *, retained: bool = False) -> Message:
    return Message(
        "miot-lab/miot/fan/get", msgspec.json.encode({"speed": speed}), retained, 0, timestamp
    )


def test_ordered_confirmations_allow_coalesced_publications() -> None:
    assert_speed_order(records(), [publication(13, 16), publication(88, 26)], 23, [13, 88])
    assert_speed_order(records(), [publication(88, 26)], 23, [13, 88])


def test_automatic_readback_waits_for_its_own_reply() -> None:
    events = records()[:5]
    for count in range(5):
        assert not automatic_speed_readback(events[:count], 13)
    assert automatic_speed_readback(events, 13)


@pytest.mark.parametrize("reply", ["down none", "down get_properties 2 1"])
def test_later_manual_or_background_reads_cannot_replace_automatic_readback(reply: str) -> None:
    events = records()
    events.insert(3, Exchange(0, "get_down", reply, 12))
    with pytest.raises(AssertionError, match="immediate readback"):
        assert_speed_order(events, [publication(88, 26)], 23, [13, 88])


def test_a_missing_readback_reply_cannot_be_replaced_by_a_later_read() -> None:
    events = records()
    events.insert(4, Exchange(0, "get_down", "down get_properties 2 5", 13))
    with pytest.raises(AssertionError, match="did not complete"):
        automatic_speed_readback(events, 13)


@pytest.mark.parametrize(
    "case",
    [
        "lost-write",
        "replayed-write",
        "reordered-writes",
        "no-readback",
        "late-readback",
        "speculative-publication",
        "stale-publication",
        "unconfirmed-publication",
        "only-retained-state",
        "missing-final-state",
        "unclocked-confirmation",
        "unclocked-publication",
    ],
)
def test_invalid_ordering_evidence_fails(case: str) -> None:
    events = records()
    messages = [publication(13, 16), publication(88, 26)]
    if case == "lost-write":
        events.pop(0)
    elif case == "replayed-write":
        events.append(Exchange(0, "get_down", "down set_properties 2 5 13", 30))
    elif case == "reordered-writes":
        events = events[5:] + events[:5]
    elif case == "no-readback":
        events[4].sent = "error"
    elif case == "late-readback":
        events.insert(6, events.pop(4))
    elif case == "speculative-publication":
        messages[0].monotonic_ns = 11
    elif case == "stale-publication":
        messages.append(publication(13, 30))
    elif case == "unconfirmed-publication":
        messages.insert(1, publication(77, 17))
    elif case == "only-retained-state":
        for message in messages:
            message.retained = True
    elif case == "missing-final-state":
        messages.pop()
    elif case == "unclocked-confirmation":
        events[2].monotonic_ns = 0
    else:
        messages[0].monotonic_ns = 0
    with pytest.raises(AssertionError):
        assert_speed_order(events, messages, 23, [13, 88])


def test_repeated_values_cannot_hide_stale_state() -> None:
    with pytest.raises(ValueError, match="distinct"):
        assert_speed_order([], [], 23, [13, 23])


def test_burst_keeps_only_inflight_and_latest_speeds() -> None:
    requested = [13, 21, 42, 67, 73, 88]
    assert assert_speed_burst(records(), [publication(88, 26)], 23, requested) == [13, 88]
    assert assert_speed_burst(records()[5:], [publication(88, 26)], 23, requested) == [88]


@pytest.mark.parametrize("case", ["backlog", "missing-latest", "unrequested", "speculative"])
def test_burst_rejects_backlogs_and_unconfirmed_state(case: str) -> None:
    requested = [13, 21, 42, 67, 73, 88]
    events = records()
    messages = [publication(88, 26)]
    if case == "backlog":
        events.insert(5, Exchange(0, "get_down", "down set_properties 2 5 42", 19))
    elif case == "missing-latest":
        events = events[:5]
    elif case == "unrequested":
        events[0].sent = "down set_properties 2 5 77"
    else:
        messages.insert(0, publication(73, 17))
    with pytest.raises(AssertionError):
        assert_speed_burst(events, messages, 23, requested)


def arm(directory: Path) -> None:
    write_json(
        directory / "write-gate.json",
        {"id": "a" * 32, "property_id": {"service": 2, "property": 5}, "value": "66"},
    )


def test_gate_holds_only_the_selected_write_once(tmp_path: Path) -> None:
    arm(tmp_path)
    assert hold_write(tmp_path, "down set_properties 2 5 37", 100) == 0
    assert (tmp_path / "write-gate.json").exists()
    assert not (tmp_path / "write-gate-held.json").exists()
    write_json(tmp_path / "write-gate-release.json", {"id": "a" * 32})
    assert hold_write(tmp_path, "down set_properties 2 5 66", 100) >= 0
    events = [
        msgspec.json.decode(line, type=GateEvent)
        for line in (tmp_path / "write-gate-events.jsonl").read_bytes().splitlines()
    ]
    assert [event.phase for event in events] == ["held", "released"]
    assert [event.milliseconds for event in events] == [100, 100]
    assert not (tmp_path / "write-gate.json").exists()
    assert not (tmp_path / "write-gate-release.json").exists()
    assert hold_write(tmp_path, "down set_properties 2 5 66", 100) == 0


def test_stale_release_cannot_bypass_gate_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    arm(tmp_path)
    write_json(tmp_path / "write-gate-release.json", {"id": "b" * 32})
    clock = iter((0.0, 0.0, 31.0))

    def sleep(_seconds: float) -> None:
        pass

    monkeypatch.setattr(gate.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(gate.time, "sleep", sleep)
    with pytest.raises(TimeoutError, match="not released"):
        hold_write(tmp_path, "down set_properties 2 5 66", 100)
    assert not (tmp_path / "write-gate-released.json").exists()


def test_shutdown_interrupts_a_held_write(tmp_path: Path) -> None:
    arm(tmp_path)
    (tmp_path / "stop").touch()
    with pytest.raises(RuntimeError, match="Lab stopped"):
        hold_write(tmp_path, "down set_properties 2 5 66", 100)


def test_gate_validates_requests_before_use(tmp_path: Path) -> None:
    write_json(tmp_path / "write-gate.json", {"id": "invalid"})
    with pytest.raises(msgspec.ValidationError):
        hold_write(tmp_path, "down set_properties 2 5 66", 100)
