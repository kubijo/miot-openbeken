"""Execute OpenBeken BL602 startup, UART, and FreeRTOS checks from its flash artifact."""

import fcntl
import hashlib
import math
import subprocess
import sys
import xml.etree.ElementTree as ET
from http.client import HTTPResponse
from pathlib import Path
from typing import NamedTuple, cast
from urllib.request import urlopen

import msgspec
import tyro
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import CONSOLE, ROOT, run, show_path, write_json

HERE = Path(__file__).resolve().parent
STATE = HERE / ".state"
PLATFORM = ROOT / "platforms/bl602/renode"
BUILD = (
    ROOT / "tools/openbeken/.state/workspace/sdk/OpenBL602/customer_app/bl602_sharedApp/build_out"
)
ROM_URL = (
    "https://raw.githubusercontent.com/pine64/bl602-re/"
    "ed05fb4072a649efec11cc242edfa8478ebf7dfc/images/rom.bin"
)
ROM_SHA256 = "71229c3fd4b0ca0e39e676c65e64b7a14f91f51c42dad9c86db3d0cf67c1c52f"
ROM_SIZE = 0x20000
FLASH_CAPACITY = 0x200000
APP_OFFSET = 0x11000
APP_ENTRY = 0x23000000


class Evidence(msgspec.Struct):
    milestone: str
    elf_sha256: str
    flash_sha256: str
    rom_sha256: str
    model_sha256: str
    platform_sha256: str
    mcu_sha256: str | None = None
    startup_sha256: str | None = None
    report_sha256: str | None = None
    fixture_sha256: dict[str, str] = msgspec.field(default_factory=dict)


class PeerMcu(NamedTuple):
    """A device's MCU that the production build drives over MIoT UART in one Robot suite."""

    suite: Path
    test: str
    image: Path
    image_sha256: str
    startup: tuple[Path, ...]
    """Scripts concatenated into the seeded autoexec.bat."""
    fixtures: tuple[Path, ...]
    """Further inputs that define the peer; they are hashed into the evidence."""
    passes: tuple[str, ...]
    """What a passing run demonstrates, for the summary table."""


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def checked_rom(path: Path) -> Path:
    """Download only the pinned ROM, and validate even an existing cached copy."""
    if not path.exists():
        CONSOLE.print("Fetching the pinned BL602 mask ROM…")
        with cast(HTTPResponse, urlopen(ROM_URL, timeout=30)) as response:
            data = response.read(ROM_SIZE + 1)
        if len(data) != ROM_SIZE or digest(data) != ROM_SHA256:
            raise ValueError("Downloaded ROM failed size/SHA-256 verification")
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_bytes(data)
        temporary.replace(path)
    data = path.read_bytes()
    if len(data) != ROM_SIZE or digest(data) != ROM_SHA256:
        raise ValueError(f"Cached ROM failed size/SHA-256 verification: {path}")
    return path


def uint(data: bytes, offset: int, size: int = 4) -> int:
    if offset < 0 or offset + size > len(data):
        raise ValueError("Truncated ELF metadata")
    return int.from_bytes(data[offset : offset + size], "little")


def validate_artifacts(elf: bytes, flash: bytes) -> None:
    """Reject mismatched artifacts before executing bytes from the flash image."""
    if len(elf) < 52 or elf[:7] != b"\x7fELF\x01\x01\x01" or uint(elf, 18, 2) != 243:
        raise ValueError("Expected a little-endian ELF32 RISC-V executable")
    if uint(elf, 16, 2) != 2 or uint(elf, 24) != APP_ENTRY:
        raise ValueError("ELF is not linked for the BL602 application entry")
    if not APP_OFFSET < len(flash) <= FLASH_CAPACITY or flash[:4] != b"BFNP":
        raise ValueError("Expected the SDK's whole flash image with a BL602 boot header")
    start, stride, count = uint(elf, 28), uint(elf, 42, 2), uint(elf, 44, 2)
    if stride < 32 or count == 0 or start < 52 or start + stride * count > len(elf):
        raise ValueError("Invalid ELF program header table")
    contains_entry = False
    for index in range(count):
        header = start + stride * index
        if uint(elf, header) != 1:
            continue
        offset, address, size = (
            uint(elf, header + 4),
            uint(elf, header + 12),
            uint(elf, header + 16),
        )
        if size == 0:
            continue
        image_offset = APP_OFFSET + address - APP_ENTRY
        if (
            address < APP_ENTRY
            or offset + size > len(elf)
            or image_offset + size > len(flash)
            or elf[offset : offset + size] != flash[image_offset : image_offset + size]
        ):
            raise ValueError("ELF loadable bytes do not match the flash artifact")
        contains_entry |= address == APP_ENTRY
    if not contains_entry:
        raise ValueError("ELF has no loadable application entry")


def monitor_path(path: Path) -> Path:
    resolved = path.resolve()
    if any(character in str(resolved) for character in ('"', "\\", "\n", "\r")):
        raise ValueError(f"Path cannot be represented safely in a Renode command: {resolved}")
    return resolved


class RunInputs:
    """Freeze loaded artifacts and reject changes to any recorded input during a run."""

    def __init__(self, directory: Path) -> None:
        self.directory = monitor_path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.contents: dict[Path, bytes] = {}

    def read(self, path: Path) -> bytes:
        path = monitor_path(path)
        data = path.read_bytes()
        if path in self.contents and self.contents[path] != data:
            raise ValueError(f"Input changed while checking: {path}")
        self.contents[path] = data
        return data

    def snapshot(self, name: str, data: bytes) -> Path:
        path = self.directory / name
        temporary = path.with_suffix(".tmp")
        temporary.write_bytes(data)
        temporary.replace(path)
        path.chmod(0o444)
        self.contents[path] = data
        return path

    def verify(self) -> None:
        for path, expected in self.contents.items():
            try:
                actual = path.read_bytes()
            except OSError as error:
                raise ValueError(f"Input unavailable after checking: {path}") from error
            if actual != expected:
                raise ValueError(f"Input changed while checking: {path}")


def check(
    elf: Path = BUILD / "bl602_sharedApp.elf",
    flash: Path = BUILD / "whole_dts40M_pt2M_boot2release_ef4015.bin",
    *,
    probe: bool = False,
    wall_timeout: float = 120,
) -> None:
    """Check UART initialization, hardware timer ticks, task execution, and peripherals.

    Build with `just dev::openbeken::manage build-bl602` first. Override both paths together
    when checking another build. The ROM download is verified and cached locally.
    Use --probe to locate the next unsupported access instead of verifying startup.

    Args:
        wall_timeout: Per-test wall-clock budget in seconds, including model compilation.
            Virtual-time deadlines in the suites remain independent of host performance.
    """
    _locked(elf, flash, probe=probe, peer=None, wall_timeout=wall_timeout)


def check_peer(
    peer: PeerMcu,
    elf: Path = BUILD / "bl602_sharedApp.elf",
    flash: Path = BUILD / "whole_dts40M_pt2M_boot2release_ef4015.bin",
    *,
    wall_timeout: float = 120,
) -> None:
    """Seed the peer's startup scripts into the build's filesystem and run its suite."""
    _locked(elf, flash, probe=False, peer=peer, wall_timeout=wall_timeout)


def _locked(
    elf: Path, flash: Path, *, probe: bool, peer: PeerMcu | None, wall_timeout: float
) -> None:
    if not math.isfinite(wall_timeout) or wall_timeout <= 0:
        raise ValueError("Wall-clock timeout must be a finite positive number of seconds")
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "run.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("Another BL602 emulator run is active") from error
        _check(elf, flash, probe=probe, peer=peer, wall_timeout=wall_timeout)


def checked_target_report(data: bytes, test: str) -> None:
    """Require the peer suite's one test, including a successful suite teardown."""
    root = ET.fromstring(data)
    suites = [suite for top in root.findall("suite") for suite in top.iter("suite")]
    tests = list(root.iter("test"))
    statuses = tests[0].findall("status") if len(tests) == 1 else []
    if (
        not suites
        or len(tests) != 1
        or tests[0].get("name") != test
        or len(statuses) != 1
        or statuses[0].get("status") != "PASS"
    ):
        raise ValueError("Production MIoT bridge report does not prove the required check passed")
    for suite in suites:
        statuses = suite.findall("status")
        if len(statuses) != 1 or statuses[0].get("status") != "PASS":
            raise ValueError("Production MIoT bridge suite did not pass")


def show_failed_tests(report: Path) -> None:
    """Show Robot's actual failure messages rather than runner cleanup chatter."""
    try:
        root = ET.fromstring(report.read_bytes())
    except OSError, ET.ParseError:
        CONSOLE.print("No completed Robot report; inspect the runner log.", style="red")
        return
    failures = [
        (test.get("name", "Unnamed test"), status.text or "Test failed")
        for test in root.iter("test")
        for status in test.findall("status")
        if status.get("status") == "FAIL"
    ]
    if not failures:
        failures = [
            (suite.get("name", "Suite"), status.text)
            for top in root.findall("suite")
            for suite in top.iter("suite")
            for status in suite.findall("status")
            if status.get("status") == "FAIL" and status.text
        ]
    if not failures:
        CONSOLE.print("Runner failed; inspect the full log for details.", style="red")
        return
    detail = Text()
    for name, message in failures[:3]:
        if detail:
            detail.append("\n\n")
        detail.append(name + "\n", style="dim")
        detail.append(message.strip())
    if len(failures) > 3:
        detail.append(f"\n\n{len(failures) - 3} more failures; see the report.", style="dim")
    CONSOLE.print(Panel(detail, title="Renode check failed", border_style="red"))


def _check(
    elf: Path, flash: Path, *, probe: bool, peer: PeerMcu | None, wall_timeout: float
) -> None:
    if probe and peer is not None:
        raise ValueError("Use the production startup probe independently of the MIoT bridge")
    miot = peer is not None
    evidence = STATE / ("target-evidence.json" if miot else "evidence.json")
    if not probe:
        evidence.unlink(missing_ok=True)
    else:
        (STATE / "probe-uart.log").unlink(missing_ok=True)
    elf, flash = monitor_path(elf), monitor_path(flash)
    for path in (elf, flash):
        if not path.is_file():
            raise FileNotFoundError(f"Build BL602 first; missing {path}")
    mode = "probe" if probe else "target" if miot else "startup"
    inputs = RunInputs(STATE / f"{mode}-inputs")
    fixture_paths = [
        *HERE.glob("*.robot"),
        *HERE.glob("*.resource"),
        *HERE.glob("models/*.cs"),
        PLATFORM / "BL602.cs",
        PLATFORM / "bl602.repl",
        HERE / "manage.py",
        HERE / "package.nix",
        ROOT / "tools/common.py",
        ROOT / "config/renode.ini",
    ]
    if peer is not None:
        fixture_paths.extend(
            [
                peer.suite,
                *peer.startup,
                *peer.fixtures,
                HERE / "filesystem.py",
                HERE / "filesystem.c",
                *(
                    ROOT / "repos/OpenBK7231T_App/src/littlefs" / name
                    for name in (
                        "lfs.c",
                        "lfs.h",
                        "lfs_util.c",
                        "lfs_util.h",
                    )
                ),
                ROOT / "repos/OpenBK7231T_App/src/logging/logging.h",
            ]
        )
    fixture_sha256 = {
        str(
            path.relative_to(HERE) if path.is_relative_to(HERE) else path.relative_to(ROOT)
        ): digest(inputs.read(path))
        for path in sorted(set(fixture_paths))
    }
    elf_data, flash_data = inputs.read(elf), inputs.read(flash)
    validate_artifacts(elf_data, flash_data)
    elf = inputs.snapshot("application.elf", elf_data)
    flash = inputs.snapshot("source-flash.bin", flash_data)
    title = (
        "BL602 hardware probe" if probe else "Production MIoT bridge" if miot else "BL602 startup"
    )
    CONSOLE.print()
    CONSOLE.print(title, style="bold")
    CONSOLE.print(f"Per-test wall-clock budget: {wall_timeout:g}s", style="dim")
    CONSOLE.print()
    mcu_sha256: str | None = None
    startup_sha256: str | None = None
    image: Path | None = None
    if peer is not None:
        from renode.filesystem import seed

        image = monitor_path(peer.image)
        image_data = inputs.read(image)
        mcu_sha256 = digest(image_data)
        if mcu_sha256 != peer.image_sha256:
            raise ValueError("Stock MCU image hash does not match the verified fixture")
        image = inputs.snapshot("stock-mcu.bin", image_data)
        startup_data = b"".join(inputs.read(path) for path in peer.startup)
        startup_sha256 = digest(startup_data)
        startup = inputs.snapshot("autoexec.bat", startup_data)
        configured = STATE / "configured-flash.bin"
        seed(startup, flash, configured)
        flash = monitor_path(configured)
        flash_data = inputs.read(flash)
        validate_artifacts(elf_data, flash_data)
        flash = inputs.snapshot("configured-flash.bin", flash_data)
    rom_data = inputs.read(checked_rom(STATE / "rom.bin"))
    if len(rom_data) != ROM_SIZE or digest(rom_data) != ROM_SHA256:
        raise ValueError("ROM changed after verification")
    rom = inputs.snapshot("mask-rom.bin", rom_data)
    results = STATE / ("probe-results" if probe else "target-results" if miot else "results")
    log = STATE / ("probe.log" if probe else "target.log" if miot else "check.log")
    report = results / "robot_output.xml"
    report.unlink(missing_ok=True)
    config = STATE / "renode.config"
    # Renode adds runtime settings to its writable copy of the tracked template.
    config.write_bytes(inputs.read(ROOT / "config/renode.ini"))
    temporary = ROOT / ".tmp"
    environment = {
        "DOTNET_EnableDiagnostics": "0",
        "DOTNET_CLI_HOME": str(temporary / "dotnet"),
        "XDG_CACHE_HOME": str(temporary / "cache"),
        "XDG_CONFIG_HOME": str(temporary / "config"),
    }
    for key in ("DOTNET_CLI_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME"):
        Path(environment[key]).mkdir(parents=True, exist_ok=True)
    suites = (
        [HERE / "probe.robot"]
        if probe
        else [peer.suite]
        if peer is not None
        else [
            HERE / "peripherals.robot",
            HERE / "boot.robot",
            HERE / "scheduler.robot",
            HERE / "application.robot",
        ]
    )
    try:
        run(
            [
                "renode-test",
                "--results-dir",
                results,
                "--renode-config",
                config,
                "--test-timeout",
                f"{wall_timeout:g} seconds",
                "--save-logs",
                "always",
                "--keep-renode-output",
                "--variable",
                f"ELF:{elf}",
                "--variable",
                f"FLASH:{flash}",
                "--variable",
                f"ROM:{rom}",
                *(["--variable", f"IMAGE:{image}"] if image is not None else []),
                *suites,
            ],
            cwd=STATE,
            env=environment,
            log=log,
            label="Run production MIoT bridge"
            if miot
            else "Run BL602 probe"
            if probe
            else "Run BL602 suites",
            failure_lines=0,
        )
    except subprocess.CalledProcessError:
        show_failed_tests(report)
        show_path("Report", results / "log.html")
        raise
    if probe:
        for line in log.read_text().splitlines():
            if line.startswith("Probe stopped:"):
                CONSOLE.print(line, markup=False)
        show_path("Report", results / "log.html")
        return
    report_data = report.read_bytes()
    if peer is not None:
        checked_target_report(report_data, peer.test)
    inputs.verify()
    write_json(
        evidence,
        Evidence(
            "production-bl602-miot-stock-mcu-controls"
            if miot
            else "production-openbeken-initialized-watchdog-active",
            digest(elf_data),
            digest(flash_data),
            ROM_SHA256,
            fixture_sha256["platforms/bl602/renode/BL602.cs"],
            fixture_sha256["platforms/bl602/renode/bl602.repl"],
            mcu_sha256,
            startup_sha256,
            digest(report_data),
            fixture_sha256,
        ),
    )
    if peer is not None:
        CONSOLE.print()
        table = Table.grid(padding=(0, 2))
        for description in peer.passes:
            table.add_row("[green]PASS[/green]", description)
        CONSOLE.print(table)
        CONSOLE.print()
        show_path("Report", results / "log.html")
        show_path("Evidence", evidence)
        return
    table = Table(box=None, show_header=False, padding=(0, 2))
    table.add_row("[green]PASS[/green]", "Flash / ELF loadable bytes match")
    table.add_row(
        "[green]PASS[/green]", "SPI NOR / XIP; both UARTs: TX, RX, FIFO, interrupts, idle timeout"
    )
    table.add_row("[green]PASS[/green]", "Firmware UART: Starting bl602 now....")
    table.add_row(
        "[green]PASS[/green]", "FreeRTOS: hardware timer ticks, context switch, two task entries"
    )
    table.add_row("[green]PASS[/green]", "SDK main task entry; both UARTs initialized by firmware")
    table.add_row(
        "[green]PASS[/green]",
        "Production RF calibration routines execute and return with synthetic inputs",
    )
    table.add_row(
        "[green]PASS[/green]", "Production OpenBeken initialization completes; watchdog active"
    )
    CONSOLE.print(table)
    CONSOLE.print(
        "MIoT controls have a separate production target bridge check.",
        style="dim",
    )
    show_path("Report", results / "log.html")
    show_path("Evidence", evidence)


if __name__ == "__main__":
    tyro.cli(check)
