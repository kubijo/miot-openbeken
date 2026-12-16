"""Assert OpenBeken MIoT driver behavior against the stock MCU image in Renode."""

import fcntl
import hashlib
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import msgspec
import tyro

_root = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(_root), str(_root / "tools")]
from common import CONSOLE, ROOT, run, show_path, write_json
from openbeken.manage import STATE as BUILD_STATE
from openbeken.manage import PeerBuild, peer_tools_digest, source_digest
from renode.manage import monitor_path, show_failed_tests

from devices.xiaomi.fan_p45.device import stock_image
from devices.xiaomi.fan_p45.renode.mcu import validate_image

HERE = Path(__file__).resolve().parent
STATE = HERE / ".state/driver"
EXPECTED = frozenset(
    {
        "Driver Completes Handshake And Reads Initial State",
        "Driver Reconciles Writes Which Stock Firmware Ignores While Off",
        "Driver Controls Power Speed Oscillation And Angle",
        "Driver Serializes Channel Writes And Reconciles Their State",
        "Driver Recovers From Silent Unknown Writes And Unknown Read Errors",
        "Driver Rejects Unsafe Values Before Sending Them To Stock Firmware",
        "Driver Continues Controls Across Periodic Refresh",
        "Driver Rejects Button Requested Network Reset By Default",
        "Driver Resets Both Networks And Preserves Settings After Button Request",
    }
)
FIXTURES = (
    "tools/renode/package.nix",
    "devices/xiaomi/fan_p45/renode/driver.py",
    "devices/xiaomi/fan_p45/device.py",
    "tools/renode/manage.py",
    "devices/xiaomi/fan_p45/renode/driver.robot",
    "tools/renode/peer.py",
    "platforms/ht32/renode/HT32.cs",
    "devices/xiaomi/fan_p45/renode/P45Controller.cs",
    "devices/xiaomi/fan_p45/renode/p45.repl",
    "devices/xiaomi/fan_p45/renode/p45.resource",
    "tools/openbeken/peer.c",
    "tools/openbeken/host_compat.h",
    "tools/openbeken/manage.py",
    "tools/common.py",
    "config/renode.ini",
    "flake.lock",
)


class Evidence(msgspec.Struct):
    milestone: str
    source_sha256: str
    binary_sha256: str
    image_sha256: str
    fixture_sha256: dict[str, str]
    passed_tests: list[str]
    report_sha256: str


def fixtures() -> dict[str, str]:
    return {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in FIXTURES}


def checked_report(data: bytes) -> list[str]:
    root = ET.fromstring(data)
    if root.tag != "robot":
        raise ValueError("Expected a Robot report")
    found: list[str] = []
    suites = (suite for top in root.findall("suite") for suite in top.iter("suite"))
    for suite in suites:
        statuses = suite.findall("status")
        if len(statuses) != 1 or statuses[0].get("status") != "PASS":
            raise ValueError("Driver bridge suite did not pass")
        for test in suite.findall("test"):
            statuses = test.findall("status")
            if len(statuses) != 1 or statuses[0].get("status") != "PASS":
                raise ValueError(f"Driver bridge test failed: {test.get('name')}")
            found.append(test.get("name", ""))
    if len(found) != len(EXPECTED) or frozenset(found) != EXPECTED:
        raise ValueError("Driver report does not contain exactly the required checks")
    return sorted(found)


def check() -> None:
    """Run the bridge against a freshly built host peer; discover build recipes with just."""
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "run.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _check()


def _check() -> None:
    evidence = STATE / "evidence.json"
    evidence.unlink(missing_ok=True)
    before = fixtures()
    binary = BUILD_STATE / "host-normal/miot-peer"
    build = msgspec.json.decode(binary.with_name("peer-build.json").read_bytes(), type=PeerBuild)
    binary_hash = hashlib.sha256(binary.read_bytes()).hexdigest()
    if (
        build.source_sha256 != source_digest()
        or build.binary_sha256 != binary_hash
        or build.harness_sha256 != peer_tools_digest()
    ):
        raise ValueError("Host peer is stale; rebuild it before running the bridge")
    image = stock_image().read_bytes()
    inspection = validate_image(image)
    snapshot = monitor_path(STATE / "image.bin")
    snapshot.write_bytes(image)
    config = STATE / "renode.config"
    config.write_bytes((ROOT / "config/renode.ini").read_bytes())
    results = STATE / "results"
    report = results / "robot_output.xml"
    report.unlink(missing_ok=True)
    CONSOLE.print("MIoT host driver and stock MCU", style="bold")
    try:
        run(
            [
                "renode-test",
                "--results-dir",
                results,
                "--renode-config",
                config,
                "--test-timeout",
                "90 seconds",
                "--save-logs",
                "always",
                "--keep-renode-output",
                "--variable",
                f"IMAGE:{snapshot}",
                "--variable",
                f"HOST:{binary}",
                HERE / "driver.robot",
            ],
            cwd=STATE,
            env={
                "DOTNET_EnableDiagnostics": "0",
                "DOTNET_CLI_HOME": str(ROOT / ".tmp/dotnet"),
                "XDG_CACHE_HOME": str(ROOT / ".tmp/cache"),
                "XDG_CONFIG_HOME": str(ROOT / ".tmp/config"),
                "PYTHONPATH": str(ROOT / "tools/renode")
                + os.pathsep
                + os.environ.get("PYTHONPATH", ""),
            },
            log=STATE / "check.log",
            label="Run controls and network recovery",
            failure_lines=0,
        )
    except subprocess.CalledProcessError:
        show_failed_tests(report)
        show_path("Report", results / "log.html")
        raise
    data = report.read_bytes()
    passed = checked_report(data)
    if (
        before != fixtures()
        or build.source_sha256 != source_digest()
        or hashlib.sha256(binary.read_bytes()).hexdigest() != binary_hash
        or snapshot.read_bytes() != image
    ):
        raise RuntimeError("Driver inputs changed during execution; rerun the check")
    write_json(
        evidence,
        Evidence(
            "openbeken-miot-stock-mcu-controls",
            build.source_sha256,
            binary_hash,
            inspection.sha256,
            before,
            passed,
            hashlib.sha256(data).hexdigest(),
        ),
    )
    CONSOLE.print(
        "PASS: MIoT controls, button-requested network reset, and saved configuration reload.",
        style="green",
    )
    show_path("Evidence", evidence)
    show_path("Report", results / "log.html")


if __name__ == "__main__":
    tyro.cli(check)
