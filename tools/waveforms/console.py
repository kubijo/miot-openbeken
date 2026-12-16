"""Log the module's console through a USB-UART adapter, optionally typing commands and scanning Wi-Fi."""

import os
import subprocess
import termios
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Annotated

import tyro
from rich.console import Console

CAPTURES = Path(__file__).resolve().parents[2] / "private/captures"
CONSOLE = Console()
# OpenBeken's BL602 console runs at 2 Mbaud;
# the stock NuttX console at 115200.
SPEEDS = {115_200: termios.B115200, 2_000_000: termios.B2000000}
# A rescan normally finishes in a few seconds.
# The capture's end waits for the last one.
SCAN_TIMEOUT = 30.0


def open_port(port: Path, baud: int, *, writable: bool) -> int:
    """Open the adapter for raw 8N1; only a writable port can drive the adapter's TXD."""
    descriptor = os.open(port, (os.O_RDWR if writable else os.O_RDONLY) | os.O_NOCTTY)
    control: list[bytes | int] = termios.tcgetattr(descriptor)[6]
    control[termios.VMIN] = 0
    control[termios.VTIME] = 1
    speed = SPEEDS[baud]
    termios.tcsetattr(
        descriptor,
        termios.TCSANOW,
        [0, 0, termios.CS8 | termios.CREAD | termios.CLOCAL, 0, speed, speed, control],
    )
    termios.tcflush(descriptor, termios.TCIFLUSH)
    return descriptor


def command_lines(items: tuple[str, ...]) -> list[str]:
    """Expand @file items into their non-blank lines, skipping // comments."""
    lines: list[str] = []
    for item in items:
        if not item.startswith("@"):
            lines.append(item)
            continue
        lines.extend(
            line
            for line in Path(item[1:]).read_text().splitlines()
            if line.strip() and not line.lstrip().startswith("//")
        )
    return lines


def scan(prefix: str) -> str:
    """Return the channel and signal of networks whose name starts with prefix, or "absent"."""
    listing = subprocess.run(
        ["nmcli", "-t", "-f", "CHAN,SIGNAL,SSID", "dev", "wifi", "list", "--rescan", "yes"],
        check=True,
        capture_output=True,
        text=True,
        timeout=SCAN_TIMEOUT,
    ).stdout
    found = [
        f"{ssid} channel {channel} signal {signal}"
        for channel, signal, ssid in (
            line.split(":", 2) for line in listing.splitlines() if line.count(":") >= 2
        )
        if ssid.startswith(prefix)
    ]
    return "; ".join(found) or "absent"


def watch(
    prefix: str,
    interval: float,
    started: float,
    stop: threading.Event,
    log: Path,
    failures: list[str],
) -> None:
    with log.open("w") as output:
        while not stop.is_set():
            elapsed = time.monotonic() - started
            try:
                result = scan(prefix)
            except subprocess.CalledProcessError as error:
                result = f"scan failed: nmcli exit {error.returncode}: {error.stderr.strip()}"
                failures.append(result)
            except (subprocess.TimeoutExpired, OSError) as error:
                result = f"scan failed: {error}"
                failures.append(result)
            line = f"{elapsed:9.3f}  {result}"
            _ = output.write(line + "\n")
            output.flush()
            CONSOLE.print(f"[cyan]scan[/] {line}", soft_wrap=True, highlight=False)
            _ = stop.wait(interval)


def console(
    label: Annotated[str, tyro.conf.Positional],
    seconds: float = 60.0,
    port: Path = Path("/dev/ttyUSB0"),
    baud: int = 2_000_000,
    watch_ssid: str | None = None,
    scan_interval: float = 10.0,
    command: Annotated[tuple[str, ...], tyro.conf.UseAppendAction] = (),
    send_after: float = 2.0,
    send_interval: float = 1.0,
) -> None:
    """Record console lines with their time since the start, optionally typing commands.

    Without commands, wire only the adapter's GND and RXD, and nothing is written to the port.
    Commands need the adapter's TXD on the module's RX and firmware that accepts UART commands.
    The capture marks each sent line by number, never by content, since lines may carry passwords.

    Args:
        label: What was done to the board; names the capture directory.
        seconds: Recording length.
        port: Adapter device.
        baud: Console speed.
        watch_ssid: Also scan for networks starting with this name and log whether they are visible.
        scan_interval: Seconds between scans; NetworkManager limits how often it rescans.
        command: A command line to type, or @file to type each of its lines; repeatable.
        send_after: Seconds before the first line is typed.
        send_interval: Seconds between typed lines; the module drops bytes until a line has run.
    """
    if baud not in SPEEDS:
        raise ValueError(f"Supported speeds: {', '.join(map(str, SPEEDS))}")
    queue = command_lines(command)
    directory = CAPTURES / f"{datetime.now():%Y%m%d-%H%M%S}-{label}"
    directory.mkdir(mode=0o700, parents=True)
    descriptor = open_port(port, baud, writable=bool(queue))
    if queue:
        # an empty line clears whatever partial line the module holds,
        # such as glitches from plugging in TXD
        _ = os.write(descriptor, b"\n")
    started = time.monotonic()
    stop = threading.Event()
    scanner = None
    scan_failures: list[str] = []
    if watch_ssid is not None:
        scanner = threading.Thread(
            target=watch,
            args=(watch_ssid, scan_interval, started, stop, directory / "scans.log", scan_failures),
        )
        scanner.start()
    pending = b""
    lines = 0
    sent = 0
    next_send = send_after
    try:
        with (directory / "console.log").open("w") as output:
            while time.monotonic() - started < seconds:
                if queue and time.monotonic() - started >= next_send:
                    _ = os.write(descriptor, queue.pop(0).encode() + b"\n")
                    elapsed = time.monotonic() - started
                    sent += 1
                    next_send = elapsed + send_interval
                    _ = output.write(f"{elapsed:9.3f}  >> line {sent} sent\n")
                    CONSOLE.print(f"[magenta]>> line {sent} sent[/]", highlight=False)
                # The read waits up to 100 ms for a first byte
                # (VTIME), so lines are stamped after it.
                pending += os.read(descriptor, 4096)
                elapsed = time.monotonic() - started
                *complete, pending = pending.split(b"\n")
                for raw in complete:
                    text = raw.rstrip(b"\r").decode(errors="backslashreplace")
                    _ = output.write(f"{elapsed:9.3f}  {text}\n")
                    CONSOLE.print(
                        f"{elapsed:9.3f}  {text}", soft_wrap=True, highlight=False, markup=False
                    )
                    lines += 1
                output.flush()
            if pending:
                _ = output.write(
                    f"{seconds:9.3f}  {pending.decode(errors='backslashreplace')} [no newline]\n"
                )
    finally:
        os.close(descriptor)
        stop.set()
        if scanner is not None:
            scanner.join()
    unsent = f", {len(queue)} commands unsent" if queue else ""
    failed = f", [red]{len(scan_failures)} scans failed[/]" if scan_failures else ""
    CONSOLE.print(
        f"\n{lines} lines, {sent} commands sent{unsent}{failed}; saved {directory}",
        soft_wrap=True,
    )


if __name__ == "__main__":
    tyro.cli(console)
