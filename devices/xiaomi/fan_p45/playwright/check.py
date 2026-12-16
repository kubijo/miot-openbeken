"""Measure Home Assistant dashboard responsiveness against a disposable lab using Playwright."""

import math
import signal
import sys
import uuid
from pathlib import Path
from typing import Annotated

import msgspec
import tyro

_root = Path(__file__).resolve().parents[4]
sys.path[:0] = [
    str(Path(__file__).resolve().parents[1] / "home-assistant"),
    str(_root),
    str(_root / "tools"),
]
from checks import checked_report
from common import CONSOLE, ROOT, run, show_path, write_json
from latency import Observation, show_measurements, verify
from manage import STATE as LAB_STATE
from manage import (
    free_port,
    interrupt_check,
    load,
    new_session,
    session_lock,
    start,
    stop,
)
from provenance import digest, load_manifest
from runtime import SESSION_ENV, browser_binary, stop_browser_processes

STATE = Path(__file__).resolve().parent / ".state"


class Evidence(msgspec.Struct):
    session: str
    observation: Observation
    inputs_sha256: dict[str, str]
    artifacts_sha256: dict[str, str]


def worker(directory: Annotated[Path, tyro.conf.Positional]) -> None:
    """Internal subprocess; the supervisor owns timeout and lab cleanup."""
    session = load(directory)
    if session.path.parent != LAB_STATE / "browser-checks":
        raise ValueError("Browser verification requires its own disposable lab")
    output = STATE / session.path.name
    output.mkdir(parents=True, exist_ok=True)
    previous = signal.signal(signal.SIGTERM, interrupt_check)
    try:
        api = start(session)
        try:
            observation = verify(session, api, output)
        finally:
            api.close()
        write_json(output / "observation.json", observation)
    finally:
        _ = signal.signal(signal.SIGTERM, previous)


def check(wall_timeout: float = 480) -> None:
    """Run one browser and lab on at most two CPUs, with bounded teardown afterward.

    Args:
        wall_timeout: Maximum worker execution time; cleanup is bounded separately.
    """
    if not math.isfinite(wall_timeout) or wall_timeout < 30:
        raise ValueError("Use a finite wall-clock budget of at least 30 seconds")
    _ = browser_binary()
    with session_lock(STATE):
        tag = uuid.uuid4().hex[:12]
        output = STATE / tag
        output.mkdir()
        ports: set[int] = set()
        while len(ports) < 2:
            ports.add(free_port())
        ha_port, mqtt_port = sorted(ports)
        session = new_session(LAB_STATE / "browser-checks" / tag, ha_port, mqtt_port)
        CONSOLE.print(
            "[bold]HA responsiveness verification[/bold]\n"
            f"Low priority; CPUs {session.cpuset}; {wall_timeout:g}s execution limit"
        )
        try:
            run(
                [
                    "timeout",
                    "--signal=TERM",
                    "--kill-after=15s",
                    f"{wall_timeout:g}s",
                    "nice",
                    "--adjustment=10",
                    "taskset",
                    "--cpu-list",
                    session.cpuset,
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "worker",
                    str(session.path),
                ],
                timeout=wall_timeout + 20,
                env={SESSION_ENV: str(session.path)},
                log=output / "check.log",
                label="Measure confirmed HA responsiveness",
            )
        finally:
            try:
                stop(load(session.path))
            finally:
                stop_browser_processes(str(session.path))
                show_path("Browser trace", output / "trace.zip")
                show_path("Full log", output / "check.log")
        report = session.path / "results/robot_output.xml"
        checked_report(report.read_bytes())
        manifest = load_manifest(session.path)
        manifest.verify(session.path)
        observation = msgspec.json.decode(
            (output / "observation.json").read_bytes(), type=Observation
        )
        artifacts = [
            report,
            session.path / "exchanges.jsonl",
            session.path / "network-events.jsonl",
            output / "trace.zip",
            output / "latency.json",
            output / "mqtt-messages.json",
            *sorted(output.glob("*.png")),
        ]
        write_json(
            output / "evidence.json",
            Evidence(
                str(session.path.relative_to(ROOT)),
                observation,
                manifest.inputs_sha256,
                {str(path.relative_to(ROOT)): digest(path) for path in artifacts},
            ),
        )
        for description in observation.passed:
            CONSOLE.print(f"[green]PASS[/green] {description}")
        show_measurements(output / "latency.json")
        show_path("Timings", output / "latency.json")
        show_path("Evidence", output / "evidence.json")


if __name__ == "__main__":
    tyro.extras.subcommand_cli_from_dict({"check": check, "worker": worker}, description=__doc__)
