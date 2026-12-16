"""Run, replay and reduce short native-driver fault campaigns without lab services."""

import fcntl
import hashlib
import os
import sys
import time
import uuid
from collections import Counter
from pathlib import Path
from typing import Annotated

import msgspec
import tyro

_root = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(_root), str(_root / "tools")]
from common import CONSOLE, ROOT, run, show_path, write_json
from openbeken.manage import STATE as BUILD_STATE
from openbeken.manage import PeerBuild, peer_tools_digest, source_digest

from devices.xiaomi.openbeken.faults import (
    Failure,
    Noise,
    Poll,
    Scenario,
    decode_scenario,
    execute,
    generate,
    reduce_failure,
)

STATE = Path(__file__).resolve().parent / ".state/faults"
BINARY = BUILD_STATE / "host-normal/miot-peer"


class Plan(msgspec.Struct, forbid_unknown_fields=True):
    scenarios: list[Scenario]
    reduce: bool
    seconds: Annotated[int, msgspec.Meta(ge=1, le=120)]
    build: PeerBuild
    fixtures: dict[str, str]


class Evidence(msgspec.Struct):
    build: PeerBuild
    fixtures: dict[str, str]
    scenarios: dict[str, str]
    logs: dict[str, str]
    scheduled: dict[str, int]
    passed: int
    actions: int


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validated_build() -> PeerBuild:
    receipt = msgspec.json.decode(BINARY.with_name("peer-build.json").read_bytes(), type=PeerBuild)
    if (
        receipt.source_sha256 != source_digest()
        or receipt.harness_sha256 != peer_tools_digest()
        or receipt.binary_sha256 != digest(BINARY)
    ):
        raise ValueError("Native peer is stale; run `just dev::openbeken::manage build-peer` first")
    return receipt


def fixture_hashes() -> dict[str, str]:
    paths = [
        Path(__file__),
        Path(__file__).with_name("faults.py"),
        ROOT / "tools/renode/peer.py",
        ROOT / "tools/common.py",
        ROOT / "pyproject.toml",
        ROOT / "uv.lock",
    ]
    return {str(path.relative_to(ROOT)): digest(path) for path in paths}


def signature(failure: Failure, scenario: Scenario) -> tuple[str, str]:
    phase = (
        type(scenario.actions[failure.action]).__name__
        if 0 <= failure.action < len(scenario.actions)
        else "setup"
        if failure.action < 0
        else "recovery"
    )
    return failure.check, phase


def shrink(binary: Path, case: Path, scenario: Scenario, failure: Failure, deadline: float) -> None:
    target = signature(failure, scenario)
    attempt = 0

    def reproduces(candidate: Scenario) -> bool:
        nonlocal attempt
        if time.monotonic() >= deadline:
            return False
        attempt += 1
        write_json(case / "reducing.json", candidate)
        result = execute(binary, case / f"replay-{attempt:03}", candidate)
        if result is None or signature(result, candidate) != target:
            return False
        write_json(case / "reduced.json", candidate)
        write_json(case / "reduced-failure.json", result)
        return True

    if failure.action >= 0 and reproduces(scenario):
        _ = reduce_failure(scenario, reproduces)


def worker(plan_path: Annotated[Path, tyro.conf.Positional]) -> None:
    """Internal worker; the public commands supervise its entire process group."""
    plan = msgspec.json.decode(plan_path.read_bytes(), type=Plan)
    directory = plan_path.parent
    binary = directory / "miot-peer"
    if digest(binary) != plan.build.binary_sha256 or fixture_hashes() != plan.fixtures:
        raise ValueError("Campaign inputs changed before execution")
    deadline = time.monotonic() + plan.seconds - 2
    scenarios: dict[str, str] = {}
    logs: dict[str, str] = {}
    scheduled: Counter[str] = Counter()
    for index, scenario in enumerate(plan.scenarios):
        case = directory / f"case-{index:04}"
        case.mkdir()
        write_json(case / "scenario.json", scenario)
        # Preserve the current input before starting a potentially crashing executable.
        write_json(directory / "running.json", scenario)
        failure = execute(binary, case / "original", scenario)
        if failure is not None:
            write_json(case / "failure.json", failure)
            write_json(case / "reduced.json", scenario)
            if plan.reduce:
                shrink(binary, case, scenario, failure, deadline)
            CONSOLE.print(
                f"[red]FAIL[/red] seed {scenario.seed}, action {failure.action}: {failure.check}"
            )
            CONSOLE.print(failure.detail, markup=False)
            show_path("Case", case / "scenario.json")
            if (case / "reduced-failure.json").exists():
                show_path("Reproduced case", case / "reduced.json")
            raise SystemExit(1)
        scenarios[str(case.relative_to(directory) / "scenario.json")] = digest(
            case / "scenario.json"
        )
        logs[str(case.relative_to(directory) / "original/host.log")] = digest(
            case / "original/host.log"
        )
        for action in scenario.actions:
            label = type(action).__name__
            if isinstance(action, Poll):
                label += ":" + action.delivery
            elif isinstance(action, Noise):
                label += ":" + action.damage
            scheduled[label] += 1
    if digest(binary) != plan.build.binary_sha256 or fixture_hashes() != plan.fixtures:
        raise ValueError("Campaign inputs changed during execution")
    write_json(
        directory / "worker-evidence.json",
        Evidence(
            plan.build,
            plan.fixtures,
            scenarios,
            logs,
            dict(scheduled),
            len(scenarios),
            sum(scheduled.values()),
        ),
    )


def supervise(scenarios: list[Scenario], *, seconds: int, reduce: bool) -> None:
    if not 1 <= seconds <= 120:
        raise ValueError("Wall-clock budget must be between 1 and 120 seconds")
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "run.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        before, fixtures = validated_build(), fixture_hashes()
        directory = STATE / uuid.uuid4().hex[:12]
        directory.mkdir()
        snapshot = directory / "miot-peer"
        snapshot.write_bytes(BINARY.read_bytes())
        snapshot.chmod(0o555)
        plan = directory / "plan.json"
        write_json(plan, Plan(scenarios, reduce, seconds, before, fixtures))
        core = min(os.sched_getaffinity(0))
        CONSOLE.print("[bold]Native MIoT fault campaign[/bold]")
        CONSOLE.print(
            f"{len(scenarios)} sequences · one core · nice +10 · {seconds}s wall-clock limit\n"
        )
        try:
            run(
                [
                    "nice",
                    "-n",
                    "10",
                    "taskset",
                    "-c",
                    str(core),
                    sys.executable,
                    Path(__file__),
                    "worker",
                    str(plan),
                ],
                log=directory / "campaign.log",
                label="Inject faults and verify recovery",
                timeout=seconds,
            )
            if validated_build() != before or fixture_hashes() != fixtures:
                raise ValueError("Source or test inputs changed during the campaign")
            evidence = msgspec.json.decode(
                (directory / "worker-evidence.json").read_bytes(), type=Evidence
            )
            if (
                evidence.passed != len(scenarios)
                or evidence.build != before
                or evidence.fixtures != fixtures
            ):
                raise ValueError("Incomplete or mismatched campaign evidence")
            (directory / "worker-evidence.json").replace(directory / "evidence.json")
            CONSOLE.print(
                f"[green]PASS[/green] {evidence.passed} sequences, {evidence.actions} generated actions and recovery"
            )
            show_path("Evidence", directory / "evidence.json")
        finally:
            show_path("Cases and logs", directory)


def check(seed: int = 0, seeds: int = 16, steps: int = 200, seconds: int = 30) -> None:
    """Exercise the existing native peer; save and reduce any failing sequence."""
    if not 1 <= seeds <= 128 or not 0 <= seed <= 2**32 - seeds:
        raise ValueError("Use 1-128 consecutive seeds within the unsigned 32-bit range")
    supervise(
        [generate(value, steps) for value in range(seed, seed + seeds)],
        seconds=seconds,
        reduce=True,
    )


def replay(case: Annotated[Path, tyro.conf.Positional], seconds: int = 30) -> None:
    """Replay a saved scenario against the current, receipt-verified native peer."""
    if case.stat().st_size > 1024 * 1024:
        raise ValueError("Scenario exceeds the 1 MiB input bound")
    supervise([decode_scenario(case.read_bytes())], seconds=seconds, reduce=False)


if __name__ == "__main__":
    tyro.extras.subcommand_cli_from_dict({"check": check, "replay": replay, "worker": worker})
