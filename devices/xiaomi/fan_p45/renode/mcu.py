"""Execute the stock fan MCU application in a minimal HT32-compatible fixture."""

import fcntl
import hashlib
import math
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Literal

import msgspec
import tyro

_root = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(_root), str(_root / "tools")]
from common import CONSOLE, ROOT, run, show_path, write_json
from ghidra.mcu import Inspection, inspect_image
from renode.manage import monitor_path, show_failed_tests

from devices.xiaomi.fan_p45.device import IMAGE_SHA256, LOAD_ADDRESS, stock_image

HERE = Path(__file__).resolve().parent
STATE = HERE / ".state/mcu"
EXPECTED_TESTS = frozenset(
    {
        "p45.Stock Firmware Polls For Module Commands",
        "p45.Stock Firmware Answers Power Property Query",
        "p45.Stock Firmware Answers Version Request",
        "p45.Stock Firmware Requests Network Reset After Holding Standby And Mode",
        "p45.Stock Firmware Switches Power And Reports Its State",
        "p45.Stock Firmware Changes Speed And Reports Its State",
        "p45.Stock Firmware Changes Operating Modes And Natural Wind Profiles",
        "p45.Stock Firmware Ignores Mode Changes While Off",
        "p45-timer.Controller Replies Keep An Untimed Fan On And Disconnect Still Shuts It Down",
        "p45-timer.MCU Rejects Corrupt Controller Checksums",
        "p45-timer.MCU Still Shuts Down When The Synthetic Controller Reports A Fault",
        "p45-timer.MCU Counts Timer Minutes And Switches Power Off On Expiry",
        "p45-timer.MCU Cancels And Reschedules Its Timer Without A Separate Enable Write",
        "p45-timer.MCU Applies Timer Bounds And Ignores Timer Writes While Off",
        "p45.Stock Firmware Changes Oscillation And Reports Its State",
        "p45.Stock Firmware Acknowledges Speed And Oscillation Writes While Off Without Applying Them",
        "p45.Stock Firmware Reports Speed Errors But Still Changes Speed",
        "p45.Stock Firmware Rejects Invalid Boolean Values And Recovers",
        "p45.Stock Firmware Changes Oscillation Angle And Accepts Intermediate Values",
        "p45.Stock Firmware Reports Angle Errors And Falls Back To Ninety Degrees",
        "p45.Stock Firmware Reports Unknown Reads And Ignores Unknown Writes",
        "p45.Stock Firmware Applies Batched Writes Before Reporting Per Property Results",
        "p45.Stock Firmware Applies A Natural Wind Profile Batched After Its Mode",
        "p45.Stock Firmware Ignores Unknown Commands And Recovers",
        "p45.Stock Firmware Ignores An Incomplete Property Tuple And Recovers",
        "p45.Stock Firmware Reports An Explicit Unknown Command Marker And Recovers",
        "p45.Stock Firmware Coerces Malformed Boolean Tokens",
        "p45-network.Stock Firmware Accepts Setup AP State During Handshake",
        "p45-network.Stock Firmware Accepts Offline State During Handshake",
        "p45-network.Stock Firmware Accepts Local State During Handshake",
        "p45-network.Stock Firmware Accepts Cloud State During Handshake",
        "p45-network.Stock Firmware Accepts Unprovisioned State During Handshake",
        "p45-network.Stock Firmware Accepts Network Changes Without Losing Fan Settings",
        "p45-network.Stock Firmware Uses Changed Replies To Periodic Network Queries",
        "p45-network.Stock Firmware Ignores Unknown Network States And Recovers",
        "p45-network.MCU Button Power Changes In Local State",
        "p45-network.MCU Button Power Changes In Cloud State",
        "p45-network.MCU Timer Expiry In Local State",
        "p45-network.MCU Timer Expiry In Cloud State",
        "p45-peripherals.UART Gates Receive And Preserves The First Byte On Overrun",
        "p45-peripherals.GPIO External Inputs Override Pullups Only While Configured As Inputs",
        "p45-peripherals.UART Prescalers And Word Length Affect Serial Data",
        "p45-peripherals.BFTM Interrupt Uses Virtual Time And Clears By Writing Zero",
        "p45-peripherals.BFTM One Shot Clears The Counter And Can Restart",
        "p45-peripherals.Watchdog Configuration Lock And Reload Key Control The Counter",
        "p45-peripherals.Unsupported Operations Remain Visible",
    }
)
FIXTURES = (
    "platforms/ht32/renode/HT32.cs",
    "devices/xiaomi/fan_p45/renode/P45Controller.cs",
    "devices/xiaomi/fan_p45/renode/p45.repl",
    "devices/xiaomi/fan_p45/renode/p45.resource",
    "devices/xiaomi/fan_p45/renode/p45.robot",
    "devices/xiaomi/fan_p45/renode/p45-network.robot",
    "devices/xiaomi/fan_p45/renode/p45-timer.robot",
    "devices/xiaomi/fan_p45/renode/p45-peripherals.robot",
    "devices/xiaomi/fan_p45/renode/mcu.py",
    "devices/xiaomi/fan_p45/device.py",
    "tools/renode/manage.py",
    "tools/renode/package.nix",
    "tools/ghidra/mcu.py",
    "tools/common.py",
    "config/renode.ini",
    "config/development.nix",
    "flake.lock",
    "pyproject.toml",
    "uv.lock",
)


BatchName = Literal[
    "peripherals",
    "controls",
    "network",
    "network-buttons",
    "network-timer-local",
    "network-timer-cloud",
    "controller-health",
    "controller-checksum",
    "controller-fault",
    "countdown",
    "cancellation",
    "timer-bounds",
]
BATCHES: dict[BatchName, str] = {
    "peripherals": "p45-peripherals.",
    "controls": "p45.Stock",
    "network": "p45-network.Stock Firmware",
    "network-buttons": "p45-network.MCU Button",
    "network-timer-local": "p45-network.MCU Timer Expiry In Local State",
    "network-timer-cloud": "p45-network.MCU Timer Expiry In Cloud State",
    "controller-health": "p45-timer.Controller Replies",
    "controller-checksum": "p45-timer.MCU Rejects Corrupt",
    "controller-fault": "p45-timer.MCU Still Shuts Down",
    "countdown": "p45-timer.MCU Counts Timer",
    "cancellation": "p45-timer.MCU Cancels And Reschedules",
    "timer-bounds": "p45-timer.MCU Applies Timer Bounds",
}


class BatchEvidence(msgspec.Struct, forbid_unknown_fields=True):
    batch: BatchName
    image_sha256: str
    fixture_sha256: dict[str, str]
    passed_tests: list[str]
    report_sha256: str


class Evidence(msgspec.Struct):
    milestone: str
    image_sha256: str
    fixture_sha256: dict[str, str]
    passed_tests: list[str]
    report_sha256: str
    batch_report_sha256: dict[BatchName, str]


def validate_image(data: bytes) -> Inspection:
    """This fixture's link address and protocol expectations belong to one verified image."""
    if hashlib.sha256(data).hexdigest() != IMAGE_SHA256:
        raise ValueError("MCU fixture requires the verified stock reference image")
    return inspect_image(data, LOAD_ADDRESS)


def passed_tests(report: bytes, expected: frozenset[str] = EXPECTED_TESTS) -> list[str]:
    """Reject partial, skipped, duplicate, or unsuccessful Robot results."""
    root = ET.fromstring(report)
    if root.tag != "robot":
        raise ValueError("Expected a Robot test report")
    found: list[str] = []
    suites = (suite for top in root.findall("suite") for suite in top.iter("suite"))
    for suite in suites:
        statuses = suite.findall("status")
        if len(statuses) != 1 or statuses[0].get("status") != "PASS":
            raise ValueError(f"MCU suite did not pass: {suite.get('name')}")
        suite_tests = suite.findall("test")
        suite_name = suite.get("name")
        if suite_tests and suite_name == "Test Suite":
            # Renode's combiner renames a lone suite rather than wrapping it.
            source = Path(suite.get("source", ""))
            if source.suffix != ".robot":
                raise ValueError("Single-suite MCU report is missing its source identity")
            suite_name = source.stem
        for test in suite_tests:
            name = f"{suite_name}.{test.get('name')}"
            statuses = test.findall("status")
            if len(statuses) != 1 or statuses[0].get("status") != "PASS":
                raise ValueError(f"MCU test did not pass: {name}")
            found.append(name)
    if len(found) != len(expected) or frozenset(found) != expected:
        raise ValueError("MCU report does not contain exactly the required tests")
    return sorted(found)


def fixture_hashes() -> dict[str, str]:
    return {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in FIXTURES}


def batch_tests(name: BatchName) -> frozenset[str]:
    return frozenset(test for test in EXPECTED_TESTS if fnmatchcase(test, f"*{BATCHES[name]}*"))


def verified_batch(
    name: BatchName, image_sha256: str, fixtures: dict[str, str]
) -> BatchEvidence | None:
    directory = STATE / "batches" / name
    try:
        record = msgspec.json.decode((directory / "passed.json").read_bytes(), type=BatchEvidence)
        report = (directory / "robot_output.xml").read_bytes()
        if (
            record.batch != name
            or record.image_sha256 != image_sha256
            or record.fixture_sha256 != fixtures
            or record.report_sha256 != hashlib.sha256(report).hexdigest()
            or record.passed_tests != passed_tests(report, batch_tests(name))
        ):
            return None
        return record
    except OSError, ValueError, ET.ParseError:
        return None


def check(
    image: Path | None = None,
    *,
    probe: bool = False,
    wall_timeout: float = 240,
    batch: BatchName | None = None,
    refresh: bool = False,
) -> None:
    """Check stock MCU behavior in resumable batches, each confined to one CPU core.

    Args:
        image: MCU image to run; defaults to the verified stock image.
        wall_timeout: Wall-clock limit for each batch, including startup and teardown.
        batch: Run only this batch; otherwise run all missing or invalid batches serially.
        refresh: Rerun selected batches even when their verified inputs still match.
    """
    if not math.isfinite(wall_timeout) or wall_timeout <= 0:
        raise ValueError("Wall-clock timeout must be a finite positive number of seconds")
    if probe and (batch is not None or refresh):
        raise ValueError("Probe mode does not accept batch selection or refresh")
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "run.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("Another MCU check or probe is running") from error
        _check(
            image or stock_image(),
            probe=probe,
            wall_timeout=wall_timeout,
            batch=batch,
            refresh=refresh,
        )


def _check(
    image: Path, *, probe: bool, wall_timeout: float, batch: BatchName | None, refresh: bool
) -> None:
    evidence = STATE / "evidence.json"
    if not probe:
        evidence.unlink(missing_ok=True)
    fixture_sha256 = fixture_hashes()
    planned = [test for name in BATCHES for test in batch_tests(name)]
    if len(planned) != len(EXPECTED_TESTS) or frozenset(planned) != EXPECTED_TESTS:
        raise ValueError("MCU batches must partition exactly the required tests")
    data = image.resolve(strict=True).read_bytes()
    inspection = validate_image(data)
    snapshot = monitor_path(STATE / "image.bin")
    snapshot.write_bytes(data)
    config = STATE / "renode.config"
    config.write_bytes((ROOT / "config/renode.ini").read_bytes())
    config_data = config.read_bytes()
    temporary = ROOT / ".tmp"
    environment = {
        "DOTNET_EnableDiagnostics": "0",
        # The runtime needs worker threads even when execution is pinned to one core.
        "DOTNET_PROCESSOR_COUNT": str(max(2, min(8, os.cpu_count() or 2))),
        "DOTNET_CLI_HOME": str(temporary / "dotnet"),
        "XDG_CACHE_HOME": str(temporary / "cache"),
        "XDG_CONFIG_HOME": str(temporary / "config"),
    }
    for key in ("DOTNET_CLI_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME"):
        Path(environment[key]).mkdir(parents=True, exist_ok=True)
    results = STATE / "results"
    report = results / "robot_output.xml"
    if not probe:
        for output in ("robot_output.xml", "log.html", "report.html"):
            (results / output).unlink(missing_ok=True)
    core = min(os.sched_getaffinity(0))
    CONSOLE.print(
        "Stock MCU probe" if probe else "Stock MCU controls and network reset", style="bold"
    )
    CONSOLE.print(
        f"Low scheduling priority; CPU core {core}; {wall_timeout:g}s wall-clock limit per batch",
        style="dim",
    )

    def unchanged() -> None:
        if fixture_sha256 != fixture_hashes() or snapshot.read_bytes() != data:
            raise RuntimeError("MCU fixture changed during execution; rerun the check")

    def execute(directory: Path, *, name: BatchName | None = None) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        # Renode persists runtime defaults on exit. Start every batch from the
        # captured source configuration; its source hash remains part of the guard.
        config.write_bytes(config_data)
        for output in ("robot_output.xml", "log.html", "report.html"):
            (directory / output).unlink(missing_ok=True)
        suite = "p45-probe" if name is None else next(iter(batch_tests(name))).partition(".")[0]
        run(
            [
                "nice",
                "--adjustment=10",
                "taskset",
                "--cpu-list",
                str(core),
                "renode-test",
                "--results-dir",
                directory,
                "--renode-config",
                config,
                "--test-timeout",
                f"{wall_timeout:g} seconds",
                "--save-logs",
                "always",
                "--keep-renode-output",
                "--variable",
                f"IMAGE:{snapshot}",
                *([] if name is None else ["--fixture", BATCHES[name]]),
                HERE / f"{suite}.robot",
            ],
            cwd=STATE,
            env=environment,
            log=directory / "check.log",
            label="Run stock MCU probe" if name is None else f"MCU batch: {name}",
            failure_lines=0,
            timeout=wall_timeout,
        )
        unchanged()

    if probe:
        directory = STATE / "probe-results"
        try:
            execute(directory)
        except subprocess.CalledProcessError, TimeoutError:
            show_failed_tests(directory / "robot_output.xml")
            show_path("Report", directory / "log.html")
            raise
        for line in (directory / "check.log").read_text().splitlines():
            if line.startswith("MCU probe stopped:"):
                CONSOLE.print(line, markup=False)
        show_path("Report", directory / "log.html")
        return

    selected: tuple[BatchName, ...] = (batch,) if batch is not None else tuple(BATCHES)
    for name in selected:
        directory = STATE / "batches" / name
        if not refresh and verified_batch(name, inspection.sha256, fixture_sha256) is not None:
            CONSOLE.print(f"[green]✓[/green] Reuse verified MCU batch: {name}")
            continue
        (directory / "passed.json").unlink(missing_ok=True)
        try:
            execute(directory, name=name)
            report_data = (directory / "robot_output.xml").read_bytes()
            record = BatchEvidence(
                name,
                inspection.sha256,
                fixture_sha256,
                passed_tests(report_data, batch_tests(name)),
                hashlib.sha256(report_data).hexdigest(),
            )
            unchanged()
            write_json(directory / "passed.json", record)
        except subprocess.CalledProcessError, TimeoutError:
            show_failed_tests(directory / "robot_output.xml")
            show_path("Report", directory / "log.html")
            raise
        show_path("Report", directory / "log.html")

    verified: dict[BatchName, BatchEvidence] = {
        name: record
        for name in BATCHES
        if (record := verified_batch(name, inspection.sha256, fixture_sha256)) is not None
    }
    unchanged()
    if len(verified) != len(BATCHES):
        missing = ", ".join(name for name in BATCHES if name not in verified)
        CONSOLE.print(f"Verified {len(verified)}/{len(BATCHES)} MCU batches. Remaining: {missing}")
        return
    # Use Robot's report combiner; do not synthesize passing test/suite statuses.
    run(
        [
            sys.executable,
            "-m",
            "robot.rebot",
            "--name",
            "Stock MCU",
            "--outputdir",
            results,
            "--output",
            "robot_output.xml",
            "--log",
            "log.html",
            "--report",
            "report.html",
            *(STATE / "batches" / name / "robot_output.xml" for name in BATCHES),
        ],
        log=STATE / "aggregate.log",
        label="Combine verified MCU reports",
        timeout=30,
    )
    report_data = report.read_bytes()
    tests = passed_tests(report_data)
    unchanged()
    if any(
        verified_batch(name, inspection.sha256, fixture_sha256) != record
        for name, record in verified.items()
    ):
        raise RuntimeError("MCU batch evidence changed during aggregation; rerun the check")
    write_json(
        evidence,
        Evidence(
            "stock-mcu-property-controls-and-errors",
            inspection.sha256,
            fixture_sha256,
            tests,
            hashlib.sha256(report_data).hexdigest(),
            {name: record.report_sha256 for name, record in verified.items()},
        ),
    )
    CONSOLE.print("PASS: all stock MCU batches verified.", style="green")
    show_path("Evidence", evidence)
    show_path("Report", results / "log.html")


if __name__ == "__main__":
    tyro.cli(check)
