"""Check development tools, source checkouts, and compiler databases."""

import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Annotated

import msgspec
import tyro
from common import ROOT
from rich.console import Console
from rich.padding import Padding
from rich.table import Table
from rich.text import Text

TOOLS = {
    "Build and runtime": ("python", "uv", "git", "gcc", "make", "bear"),
    "Language servers": (
        "clangd",
        "nixd",
        "basedpyright",
        "bash-language-server",
        "yaml-language-server",
        "marksman",
        "taplo",
    ),
    "Services": ("docker", "mosquitto_pub"),
}
CONSOLE = Console(markup=False, highlight=False)
STATUS_STYLES = {"OK": "green", "READY": "green", "MISSING": "red", "ERROR": "red"}


class NodePackage(msgspec.Struct):
    name: str
    version: str


def heading(title: str) -> None:
    CONSOLE.print()
    CONSOLE.print(title, style="bold")


def row(name: str, status: str, detail: str, origin: str | None = None) -> None:
    table = Table.grid(padding=(0, 2))
    table.add_column(width=22)
    table.add_column(width=7)
    table.add_column(width=16 if origin is not None else None)
    cells = [Text(name), Text(status, style=STATUS_STYLES.get(status, "yellow")), Text(detail)]
    if origin is not None:
        table.add_column()
        cells.append(Text(origin))
    table.add_row(*cells)
    CONSOLE.print(Padding(table, (0, 0, 0, 2), expand=False))


def path_detail(path: str | Path, *, full: bool = False) -> None:
    location = Path(path)
    label = str(location)
    if not full:
        if location.is_relative_to(ROOT):
            label = f"./{location.relative_to(ROOT)}"
        elif location.is_relative_to(Path.home()):
            label = f"~/{location.relative_to(Path.home())}"
        else:
            label = re.sub(r"^/nix/store/[a-z0-9]{32}-", "/nix/store/…-", label)
    CONSOLE.print(Text(f"    {label}", style="dim"), soft_wrap=True)


def source(path: str) -> str:
    location = Path(path)
    if location.is_relative_to("/nix/store"):
        return "Nix"
    if location.is_relative_to(Path.home() / ".nix-profile"):
        return "Nix profile"
    if "/.linuxbrew/" in path or location.is_relative_to("/opt/homebrew"):
        return "Homebrew"
    if any(location.is_relative_to(prefix) for prefix in ("/usr", "/bin", "/sbin")):
        return "System"
    return "User PATH"


def tool_version(command: str, path: str) -> str:
    if command == "yaml-language-server":
        # This server has no version flag; read the installed Node package instead.
        for directory in Path(path).resolve().parents:
            for manifest in (
                directory / "package.json",
                directory / "lib/node_modules/yaml-language-server/package.json",
            ):
                if manifest.is_file():
                    package = msgspec.json.decode(manifest.read_bytes(), type=NodePackage)
                    if package.name == command:
                        return package.version
        raise ValueError("Installed package metadata not found")

    flags = {
        "gcc": ["-dumpfullversion"],
        "mosquitto_pub": ["--help"],
    }.get(command, ["--version"])
    result = subprocess.run([path, *flags], capture_output=True, text=True, check=False, timeout=5)
    # Mosquitto uses exit status 1 even when printing its help/version banner.
    if command != "mosquitto_pub" or result.returncode not in (0, 1):
        result.check_returncode()
    banner = (result.stdout or result.stderr).strip()
    match = re.search(r"\b\d+(?:\.\d+)+(?:[-+][\w.]+)?\b|\b\d{4}-\d{2}-\d{2}\b", banner)
    if match is None:
        raise ValueError("Version not found in command output")
    return match.group()


def checkouts() -> bool:
    heading("Source checkouts")
    try:
        result = subprocess.run(
            ["git", "submodule", "status"], cwd=ROOT, capture_output=True, text=True, check=False
        )
    except OSError as error:
        row("git", "ERROR", str(error))
        return True
    if result.returncode:
        row("git", "ERROR", result.stderr.strip())
        return True
    for line in result.stdout.splitlines():
        revision, name, *description = line[1:].split(maxsplit=2)
        label = description[0].strip("()").removeprefix("heads/") if description else ""
        detail = f"{label} ({revision[:8]})" if label else revision[:8]
        status = {" ": "OK", "-": "INIT", "+": "CHANGED", "U": "ERROR"}[line[0]]
        row(name, status, detail)
    return False


def main(
    verbose: Annotated[int, tyro.conf.UseCounterAction, tyro.conf.arg(aliases=["-v"])] = 0,
) -> int:
    """Check development tools, source checkouts, and compiler databases.

    Args:
        verbose: Show shortened paths and version-query errors; use -vv for full paths.
    """
    CONSOLE.print("Development environment", style="bold")
    CONSOLE.print(f"  {ROOT}", style="dim", soft_wrap=True)

    missing: list[str] = []
    for group, commands in TOOLS.items():
        heading(group)
        for index, command in enumerate(commands):
            if verbose and index:
                CONSOLE.print()
            path = shutil.which(command)
            if path is None:
                row(command, "MISSING", "Not on PATH")
                missing.append(command)
                continue
            error: Exception | None = None
            try:
                version = tool_version(command, path)
            except (OSError, ValueError, KeyError, subprocess.SubprocessError) as failure:
                version = "unknown"
                error = failure
            row(command, "OK" if error is None else "WARN", version, source(path))
            if verbose:
                path_detail(path, full=verbose > 1)
                if error is not None:
                    CONSOLE.print(Text(f"    Version query: {error}", style="dim"), soft_wrap=True)

    git_failed = checkouts()
    heading("Code navigation")
    directory = ROOT / "tools/openbeken/.state/ide"
    database = directory / "compile_commands.json"
    ready = database.is_file()
    if ready:
        target = directory / "target"
        detail = target.read_text().strip() if target.is_file() else "Compiler database found"
        row("OpenBeken", "READY", detail)
        if verbose:
            path_detail(database, full=verbose > 1)
    else:
        row("OpenBeken", "SETUP", "Run just dev::setup")

    total = sum(len(commands) for commands in TOOLS.values())
    CONSOLE.print()
    CONSOLE.print(
        f"{total - len(missing)}/{total} tools available; "
        + f"compiler database {'ready' if ready else 'missing'}."
    )
    if not verbose:
        CONSOLE.print(
            "Use --verbose for paths and version-query details; -vv for full paths.", style="dim"
        )
    return int(bool(missing) or git_failed)


if __name__ == "__main__":
    sys.exit(tyro.cli(main))
