"""Run the slow verification checks in sequence, building the OpenBeken peer once."""

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import tyro
from common import CONSOLE, ROOT, CommandError, CommandTimeoutError, run
from rich.table import Table

STATE = Path(__file__).resolve().parent / ".state/suite"

type StepName = Literal[
    "host",
    "host-asan",
    "host-ubsan",
    "flash-vars",
    "faults",
    "mqtt",
    "renode",
    "target",
    "mcu",
    "driver",
    "ha",
    "latency",
]


@dataclass(frozen=True)
class Step:
    script: str
    args: tuple[str, ...] = ()
    needs_peer: bool = False


STEPS: dict[StepName, Step] = {
    "host": Step("tools/openbeken/manage.py", ("test-host", "normal")),
    "host-asan": Step("tools/openbeken/manage.py", ("test-host", "asan")),
    "host-ubsan": Step("tools/openbeken/manage.py", ("test-host", "ubsan")),
    "flash-vars": Step("tools/openbeken/flash_vars.py"),
    "faults": Step("devices/xiaomi/openbeken/fault_check.py", ("check",), needs_peer=True),
    "mqtt": Step("tools/openbeken/network.py", needs_peer=True),
    "renode": Step("tools/renode/manage.py"),
    "target": Step("devices/xiaomi/fan_p45/renode/target.py"),
    "mcu": Step("devices/xiaomi/fan_p45/renode/mcu.py"),
    "driver": Step("devices/xiaomi/fan_p45/renode/driver.py", needs_peer=True),
    "ha": Step("devices/xiaomi/fan_p45/home-assistant/manage.py", ("check",), needs_peer=True),
    "latency": Step("devices/xiaomi/fan_p45/playwright/check.py", ("check",), needs_peer=True),
}
PEER = Step("tools/openbeken/manage.py", ("build-peer", "normal"))


type Result = Literal["pass", "fail", "no peer"]
RESULT_STYLES: dict[Result, str] = {
    "pass": "[green]pass[/green]",
    "fail": "[red]fail[/red]",
    "no peer": "[red]no peer[/red]",
}


def python(step: Step) -> list[str]:
    return ["nice", "-n", "19", "python", str(ROOT / step.script), *step.args]


def attempt(step: Step, name: str, timeout: float) -> bool:
    try:
        run(python(step), log=STATE / f"{name}.log", label=name, timeout=timeout)
    except CommandError, CommandTimeoutError:
        return False
    return True


def suite(only: tuple[StepName, ...] = (), timeout: float = 1800) -> None:
    """Run every slow check, or only the named ones, and report each step's result and time.

    Args:
        only: Steps to run, in suite order; all of them when empty.
        timeout: Wall-clock limit per step, in seconds.
    """
    selected: list[StepName] = [name for name in STEPS if not only or name in only]
    results: list[tuple[StepName, Result, float]] = []
    peer_built: bool | None = None
    for name in selected:
        step = STEPS[name]
        started = time.monotonic()
        if step.needs_peer and peer_built is None:
            peer_built = attempt(PEER, "peer", timeout)
        result: Result
        if step.needs_peer and not peer_built:
            result = "no peer"
        else:
            result = "pass" if attempt(step, name, timeout) else "fail"
        results.append((name, result, time.monotonic() - started))
    table = Table("Step", "Result", "Seconds")
    for name, result, seconds in results:
        table.add_row(name, RESULT_STYLES[result], f"{seconds:.0f}")
    CONSOLE.print(table)
    if any(result != "pass" for _, result, _ in results):
        raise SystemExit(1)


if __name__ == "__main__":
    tyro.cli(suite)
