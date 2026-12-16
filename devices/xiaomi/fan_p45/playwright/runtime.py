"""Locate the Nix browser matching the locked Playwright Python driver."""

import os
import signal
import time
from contextlib import suppress
from pathlib import Path

import msgspec
import playwright

SESSION_ENV = "XIAOMI_FANS_PLAYWRIGHT_SESSION"


class BrowserSpec(msgspec.Struct):
    name: str
    revision: str


class Browsers(msgspec.Struct):
    browsers: list[BrowserSpec]


def chromium_binary(root: Path, manifest: bytes) -> Path:
    specs = msgspec.json.decode(manifest, type=Browsers).browsers
    revisions = [browser.revision for browser in specs if browser.name == "chromium"]
    if len(revisions) != 1 or not revisions[0].isdigit():
        raise ValueError("Playwright must declare exactly one numeric Chromium revision")
    binaries = list((root / f"chromium-{revisions[0]}").glob("chrome-linux*/chrome"))
    if len(binaries) != 1 or not binaries[0].is_file():
        raise RuntimeError(
            "The locked Playwright client and Nix Chromium do not match; "
            "align their browser revisions and rebuild the analysis shell"
        )
    return binaries[0]


def browser_binary() -> Path:
    node = os.environ.get("PLAYWRIGHT_NODEJS_PATH", "")
    browsers = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "")
    if not node or not Path(node).is_file() or not browsers:
        raise RuntimeError("Enter the analysis shell to use its pinned Node and Chromium")
    manifest = Path(playwright.__file__).parent / "driver/package/browsers.json"
    return chromium_binary(Path(browsers), manifest.read_bytes())


def owned_processes(session: str) -> set[int]:
    marker = f"{SESSION_ENV}={session}".encode()
    owned: set[int] = set()
    for process in Path("/proc").glob("[0-9]*"):
        try:
            if marker in (process / "environ").read_bytes().split(b"\0"):
                owned.add(int(process.name))
        except OSError:
            continue
    return owned


def stop_browser_processes(session: str) -> None:
    """Reap tagged browser descendants even if a hard timeout killed their worker."""
    for signum in (signal.SIGTERM, signal.SIGKILL):
        for pid in owned_processes(session):
            with suppress(ProcessLookupError):
                os.kill(pid, signum)
        until = time.monotonic() + 3
        while owned_processes(session) and time.monotonic() < until:
            time.sleep(0.05)
    if owned_processes(session):
        raise RuntimeError("Browser verification processes survived shutdown")
