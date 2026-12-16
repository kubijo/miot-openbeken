"""Check fault-oracle sensitivity, replay validation and deterministic reduction."""

from collections import deque
from pathlib import Path
from typing import override

import msgspec
import pytest
from renode.peer import Peer

from devices.xiaomi.openbeken.faults import (
    Failure,
    Noise,
    Oracle,
    Poll,
    Restart,
    Scenario,
    ViolationError,
    Wait,
    Write,
    decode_scenario,
    execute,
    generate,
    reduce_failure,
)


class Reply(msgspec.Struct):
    request: str
    uart: str = ""
    changes: dict[int, int] = msgspec.field(default_factory=dict)
    result: int = 0


class ScriptedPeer(Peer):
    def __init__(self, replies: list[Reply]) -> None:
        super().__init__()
        self.channels = (0,) * 64
        self.replies: deque[Reply] = deque(replies)

    @override
    def request(self, text: str) -> str:
        reply = self.replies.popleft()
        assert text == reply.request
        channels = list(self.channels)
        for channel, value in reply.changes.items():
            channels[channel] = value
        self.channels = tuple(channels)
        self.result = reply.result
        return reply.uart


def uart(text: str, reply: str, changes: dict[int, int] | None = None) -> Reply:
    return Reply("uart " + text.encode().hex(), reply, changes or {})


def test_generated_cases_round_trip_and_cover_fault_families() -> None:
    cases = [generate(seed, 200) for seed in range(16)]
    for case in cases:
        assert msgspec.json.encode(case) == msgspec.json.encode(generate(case.seed, 200))
        assert decode_scenario(msgspec.json.encode(case)) == case
        assert len(case.actions) == 200
    actions = [action for case in cases for action in case.actions]
    assert {a.delivery for a in actions if isinstance(a, Poll)} == {
        "reply",
        "drop",
        "error",
        "wrong-id",
        "duplicate",
        "late",
    }
    assert {a.damage for a in actions if isinstance(a, Noise)} == {
        "atomic",
        "overflow",
        "binary",
        "long",
        "empty",
        "unknown",
        "timeout",
    }


@pytest.mark.parametrize(
    "data",
    [
        b'{"seed":0,"actions":[{"type":"Wait","milliseconds":5001}]}',
        b'{"seed":0,"actions":[{"type":"Write","property":99,"value":1}]}',
        b'{"seed":0,"actions":[{"type":"Poll","delivery":"fake"}]}',
        b'{"seed":0,"actions":[{"type":"Notify","property":1,"value":2}]}',
        b'{"seed":0,"actions":[{"type":"Restart","surprise":true}]}',
        b'{"seed":0,"actions":[],"version":2}',
    ],
)
def test_external_scenarios_are_validated(data: bytes) -> None:
    with pytest.raises(ValueError):
        _ = decode_scenario(data)


def test_write_ack_cannot_be_used_as_channel_evidence() -> None:
    peer = ScriptedPeer(
        [
            Reply("command miotSet 2 5 37"),
            uart("get_down\r", "down set_properties 2 5 37\r"),
            uart("result 2 5 0\r", "ok\r", {2: 37}),
        ]
    )
    oracle = Oracle(peer)
    oracle.act(Write(5, 37))
    with pytest.raises(ViolationError, match="Expected") as caught:
        oracle.act(Poll())
    assert caught.value.check == "observed-state"


def test_write_replay_after_missed_reply_is_rejected() -> None:
    peer = ScriptedPeer(
        [
            Reply("command miotSet 2 5 37"),
            uart("get_down\r", "down set_properties 2 5 37\r"),
            uart("get_down\r", "down set_properties 2 5 37\r"),
        ]
    )
    oracle = Oracle(peer)
    oracle.act(Write(5, 37))
    oracle.act(Poll("drop"))
    with pytest.raises(ViolationError) as caught:
        oracle.act(Poll())
    assert caught.value.check == "write-replay"


def test_restart_cancels_admitted_writes() -> None:
    peer = ScriptedPeer(
        [
            Reply("command miotSet 2 5 37"),
            uart("model fault.fixture\r", "ok\r"),
            uart("net\r", "unprov\r"),
            uart("get_down\r", "down set_properties 2 5 37\r"),
        ]
    )
    oracle = Oracle(peer)
    oracle.act(Write(5, 37))
    oracle.act(Restart())
    with pytest.raises(ViolationError) as caught:
        oracle.act(Poll())
    assert caught.value.check == "write-replay"


def test_partial_and_malformed_notifications_cannot_mutate_channels() -> None:
    for data in (b"properties_changed 2 1 tru", b"properties_changed 2 1 true 2 5 bad\r"):
        reply = "error\r" if data.endswith(b"\r") else ""
        peer = ScriptedPeer([Reply("uart " + data.hex(), reply, {1: 1})])
        with pytest.raises(ViolationError) as caught:
            Oracle(peer).uart(data, reply)
        assert caught.value.check == "observed-state"


def test_recovery_requires_fresh_reads_even_if_channels_already_match() -> None:
    peer = ScriptedPeer([Reply("command miotPoll"), uart("get_down\r", "down none\r")])
    with pytest.raises(ViolationError, match="Not all mappings"):
        Oracle(peer).recover()


def test_reducer_retains_required_order_and_reproduces_every_accepted_candidate() -> None:
    case = Scenario(13, [Wait(1), Write(5, 37), Wait(2), Restart(), Noise("atomic"), Wait(3)])
    calls = 0

    def reproduces(candidate: Scenario) -> bool:
        nonlocal calls
        calls += 1
        return Write(5, 37) in candidate.actions and Noise("atomic") in candidate.actions

    reduced = reduce_failure(case, reproduces, attempts=40)
    assert reduced == Scenario(13, [Write(5, 37), Noise("atomic")])
    assert calls <= 40
    assert len(case.actions) == 6


def test_reducer_does_not_claim_success_for_nonreproducing_candidates() -> None:
    case = Scenario(0, [Wait(1), Restart()])
    assert reduce_failure(case, lambda _: False, attempts=3) == case
    assert reduce_failure(case, lambda _: True) == Scenario(0, [])


def test_execution_closes_peer_and_preserves_original_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from devices.xiaomi.openbeken import faults

    closed: list[bool] = []

    def start(_peer: faults.FaultPeer, _binary: str, _directory: str) -> None:
        raise TimeoutError("deliberate startup failure")

    def close(_peer: faults.FaultPeer) -> None:
        closed.append(True)
        raise RuntimeError("exit failure")

    monkeypatch.setattr(faults.FaultPeer, "start_peer", start)
    monkeypatch.setattr(faults.FaultPeer, "close_peer", close)
    assert execute(tmp_path / "peer", tmp_path / "run", Scenario(0, [])) == Failure(
        "peer-TimeoutError",
        -1,
        "deliberate startup failure",
    )
    assert closed == [True]


def test_failed_campaign_saves_reproduced_reduction_and_never_success_evidence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from common import write_json
    from openbeken.manage import PeerBuild

    from devices.xiaomi.openbeken import fault_check

    binary = tmp_path / "miot-peer"
    binary.write_bytes(b"unused: native execution is replaced by a deliberate violation")
    build = PeerBuild("source", fault_check.digest(binary), "harness")
    case = Scenario(7, [Wait(1), Write(5, 37), Wait(2), Noise("atomic"), Restart()])
    write_json(
        tmp_path / "plan.json",
        fault_check.Plan([case], reduce=True, seconds=30, build=build, fixtures={}),
    )

    def fixtures() -> dict[str, str]:
        return {}

    monkeypatch.setattr(fault_check, "fixture_hashes", fixtures)

    def fail(_binary: Path, _directory: Path, candidate: Scenario) -> Failure | None:
        if Write(5, 37) in candidate.actions and Noise("atomic") in candidate.actions:
            return Failure("observed-state", candidate.actions.index(Noise("atomic")), "mutation")
        return None

    monkeypatch.setattr(fault_check, "execute", fail)
    with pytest.raises(SystemExit) as caught:
        fault_check.worker(tmp_path / "plan.json")
    assert caught.value.code == 1
    original = decode_scenario((tmp_path / "case-0000/scenario.json").read_bytes())
    reduced = decode_scenario((tmp_path / "case-0000/reduced.json").read_bytes())
    assert original == case
    assert reduced.actions == [Write(5, 37), Noise("atomic")]
    assert fail(binary, tmp_path, reduced) is not None
    assert (tmp_path / "case-0000/reduced-failure.json").exists()
    assert not (tmp_path / "worker-evidence.json").exists()
    assert not (tmp_path / "evidence.json").exists()


def test_reducer_does_not_substitute_a_different_failure() -> None:
    from devices.xiaomi.openbeken.fault_check import signature

    case = Scenario(0, [Write(5, 37), Noise("atomic")])
    first = Failure("observed-state", 1, "notification changed state")
    assert signature(first, case) != signature(
        Failure("observed-state", 0, "write changed state"), case
    )
    assert signature(first, case) != signature(Failure("peer-exit", 1, "crash"), case)
