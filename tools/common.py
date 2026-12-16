"""Shared process and compilation-database helpers for the bench tools."""

import math
import os
import shlex
import shutil
import signal
import subprocess
from collections import deque
from collections.abc import Generator, Iterable, Mapping, Sequence
from contextlib import contextmanager, suppress
from functools import cache
from pathlib import Path
from threading import Event, Timer, current_thread, main_thread
from time import perf_counter
from types import FrameType
from typing import Never

import msgspec
import tyro
from rich.console import Console
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn, TimeElapsedColumn
from rich.table import Table
from rich.text import Text
from rich.traceback import install

ROOT = Path(__file__).resolve().parents[1]
CONSOLE = Console()
install(console=CONSOLE, suppress=[tyro], show_locals=False, max_frames=6, extra_lines=1)


class CommandError(subprocess.CalledProcessError):
    """Preserve subprocess details without dumping every argument into a traceback."""

    def __init__(self, code: int, command: list[str], label: str) -> None:
        super().__init__(code, command)
        self.label = label

    def __str__(self) -> str:
        return f"{self.label} failed (exit {self.returncode})"


class CommandTimeoutError(TimeoutError):
    def __init__(self, label: str, timeout: float) -> None:
        super().__init__(f"{label} exceeded its {timeout:g}s wall-clock budget")


@contextmanager
def managed_process(
    command: list[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    capture: bool,
    timeout: float | None,
    label: str,
) -> Generator[subprocess.Popen[str]]:
    """Bound the entire process group, including silent or orphaned descendants."""
    if timeout is None:
        with subprocess.Popen(
            command,
            cwd=cwd,
            env=env,
            text=True,
            stdout=subprocess.PIPE if capture else None,
            stderr=subprocess.STDOUT if capture else None,
        ) as process:
            yield process
        return
    if current_thread() is not main_thread():
        raise RuntimeError("Bounded commands require the main thread for signal cleanup")

    def terminate(signum: int, _frame: FrameType | None) -> Never:
        raise SystemExit(128 + signum)

    previous_handler = signal.signal(signal.SIGTERM, terminate)
    expired = Event()
    process: subprocess.Popen[str] | None = None
    timer: Timer | None = None

    def kill_group() -> None:
        if process is None:
            return
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)

    def deadline() -> None:
        expired.set()
        kill_group()

    try:
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=env,
            text=True,
            start_new_session=True,
            stdout=subprocess.PIPE if capture else None,
            stderr=subprocess.STDOUT if capture else None,
        )
        timer = Timer(timeout, deadline)
        timer.daemon = True
        timer.start()
        yield process
    finally:
        try:
            if timer is not None:
                timer.cancel()
                if timer.ident is not None:
                    timer.join()
            kill_group()
            if process is not None:
                _ = process.wait()
                if process.stdout is not None:
                    process.stdout.close()
        finally:
            _ = signal.signal(signal.SIGTERM, previous_handler)
    if expired.is_set():
        raise CommandTimeoutError(label, timeout)


def show_path(label: str, path: Path) -> None:
    """Show a compact, clickable location without expanding long paths across lines."""
    resolved = path.resolve()
    display = str(resolved.relative_to(ROOT)) if resolved.is_relative_to(ROOT) else str(path)
    label_width = max(10, len(label) + 2)
    available = max(1, CONSOLE.width - label_width - 2)
    if len(display) > available:
        display = "…" + display[-(available - 1) :] if available > 1 else "…"
    table = Table.grid(padding=(0, 2), expand=False)
    table.add_column(style="dim", width=label_width, no_wrap=True)
    table.add_column(overflow="ellipsis", no_wrap=True)
    table.add_row(
        f"  {label}",
        Text(display, style=f"dim link {resolved.as_uri()}"),
    )
    CONSOLE.print(table)


def process_result(label: str, started: float, *, success: bool) -> None:
    table = Table.grid(padding=(0, 2))
    table.add_row(
        Text("✓" if success else "✗", style="green" if success else "red"),
        Text(label),
        Text(f"{perf_counter() - started:.1f}s", style="dim"),
    )
    CONSOLE.print(table)


class CompileCommand(msgspec.Struct, omit_defaults=True):
    directory: str
    file: str
    arguments: list[str] | None = None
    command: str | None = None


def run(
    args: Iterable[str | Path],
    *,
    cwd: Path = ROOT,
    env: Mapping[str, str] | None = None,
    log: Path | None = None,
    label: str | None = None,
    failure_lines: int = 12,
    timeout: float | None = None,
) -> None:
    if timeout is not None and (not math.isfinite(timeout) or timeout <= 0):
        raise ValueError("Command timeout must be finite and positive")
    command = [str(arg) for arg in args]
    description = label or Path(command[0]).name
    process_env = os.environ | (env or {})
    if log is None:
        CONSOLE.print(Text(f"[{cwd}] {shlex.join(command)}", style="dim"))
        if timeout is None:
            _ = subprocess.run(command, cwd=cwd, env=process_env, check=True)
            return
        with managed_process(
            command, cwd=cwd, env=process_env, capture=False, timeout=timeout, label=description
        ) as process:
            code = process.wait()
        if code:
            raise CommandError(code, command, description)
        return
    log.parent.mkdir(parents=True, exist_ok=True)
    tail: deque[str] = deque(maxlen=failure_lines)
    started = perf_counter()
    try:
        with (
            Progress(
                SpinnerColumn(),
                TextColumn("{task.description}", markup=False),
                TimeElapsedColumn(),
                console=CONSOLE,
                transient=True,
            ) as progress,
            log.open("w") as stream,
        ):
            progress.add_task(description, total=None)
            stream.write(f"[{cwd}] {shlex.join(command)}\n")
            stream.flush()
            with managed_process(
                command, cwd=cwd, env=process_env, capture=True, timeout=timeout, label=description
            ) as process:
                assert process.stdout is not None
                for line in process.stdout:
                    stream.write(line)
                    stream.flush()
                    tail.append(line)
                code = process.wait()
    except OSError, KeyboardInterrupt:
        process_result(description, started, success=False)
        show_path("Log", log)
        raise
    process_result(description, started, success=code == 0)
    if code:
        excerpt = Text.from_ansi("".join(tail))
        excerpt.rstrip()
        if excerpt:
            CONSOLE.print(Panel(excerpt, title="Last log lines", border_style="red"))
        show_path("Full log", log)
        raise CommandError(code, command, description)


def output(args: Iterable[str | Path], *, cwd: Path = ROOT) -> str:
    return subprocess.check_output([str(arg) for arg in args], cwd=cwd, text=True).strip()


def flake_packages(*packages: str) -> list[Path]:
    """Build the workspace flake's packages on demand, keeping large inputs out of the shell."""
    command = ["nix", "build", *[f"{ROOT}#{package}" for package in packages]]
    return [Path(path) for path in output([*command, "--no-link", "--print-out-paths"]).split()]


def firmware(args: Iterable[str | Path]) -> list[str]:
    return ["firmware-env", "-c", 'exec "$@"', "--", *map(str, args)]


def jobs() -> int:
    return max(1, int(os.environ.get("XIAOMI_FANS_JOBS", min(8, os.cpu_count() or 1))))


def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(msgspec.json.format(msgspec.json.encode(data), indent=2) + b"\n")
    temporary.replace(path)


def compilation_database(
    raw: Path,
    destination: Path,
    mappings: Sequence[tuple[Path, Path]],
    *,
    include_front: Path | None = None,
    compiler_paths: Sequence[Path] = (),
) -> None:
    """Keep real build flags, expose editable sources, and resolve compiler headers."""
    commands = msgspec.json.decode(raw.read_bytes(), type=list[CompileCommand])
    includes_cache: dict[tuple[str, str, tuple[str, ...]], list[str]] = {}
    mappings = [(staged.resolve(), original) for staged, original in mappings]

    @cache
    def rebase(path: str | Path) -> str:
        resolved = Path(path).resolve()
        for staged, original in mappings:
            try:
                candidate = original / resolved.relative_to(staged)
            except ValueError:
                continue
            if candidate.exists():
                return str(candidate)
        return str(resolved)

    result: list[CompileCommand] = []
    for entry in commands:
        directory = Path(entry.directory)
        original_args = entry.arguments or shlex.split(entry.command or "")
        if not original_args:
            raise ValueError(f"No compiler arguments for {entry.file} in {raw}")
        source_path = Path(entry.file)
        if not source_path.is_absolute():
            source_path = directory / source_path
        original_source = str(source_path.resolve())
        source = rebase(source_path)
        args = [original_args[0]]
        path_follows = False
        skip_next = False
        for arg in original_args[1:]:
            if skip_next:
                skip_next = False
                continue
            if path_follows:
                args.append(rebase(directory / arg))
                path_follows = False
            elif arg in ("-I", "-isystem", "-iquote", "-include", "-imacros", "--sysroot"):
                args.append(arg)
                path_follows = True
            elif arg.startswith("-I") and len(arg) > 2:
                args.append("-I" + rebase(directory / arg[2:]))
            elif arg == "-o":
                skip_next = True
            elif arg in (
                "-fno-tree-switch-conversion",
                "-fstrict-volatile-bitfields",
                "-fno-tree-loop-distribute-patterns",
                "-fno-ipa-sra",
                "-fno-ipa-cp",
                "-fno-ipa-cp-clone",
                "-fno-tree-slp-vectorize",
            ):
                continue
            elif arg == entry.file or (
                not arg.startswith("-") and str((directory / arg).resolve()) == original_source
            ):
                args.append(source)
            else:
                args.append(arg)
        compiler = shutil.which(args[0])
        if compiler is None:
            compiler = next(
                (str(path / args[0]) for path in compiler_paths if (path / args[0]).is_file()),
                args[0],
            )
        args[0] = compiler
        language = "c++" if source.endswith((".cpp", ".cc", ".cxx")) else "c"
        arch_flags = tuple(arg for arg in args if arg.startswith(("-march=", "-mabi=")))
        key = (compiler, language, arch_flags)
        if key not in includes_cache:
            query = [compiler, *arch_flags, "-E", "-v", "-x", language, "-"]
            if "riscv" in compiler:
                query = firmware(query)
            completed = subprocess.run(
                query,
                input="",
                text=True,
                capture_output=True,
                cwd=directory,
                check=True,
            )
            paths: list[str] = []
            collecting = False
            for line in completed.stderr.splitlines():
                if "#include <...> search starts here:" in line:
                    collecting = True
                elif "End of search list." in line:
                    collecting = False
                elif collecting:
                    paths.append(line.strip())
            includes_cache[key] = paths
        for path in includes_cache[key]:
            args.extend(["-isystem", path])
        if "riscv" in compiler:
            args.append("--target=riscv32-unknown-elf")
        if include_front:
            args[1:1] = ["-I" + str(include_front)]
        # Bear may canonicalize the source argument differently from its file field.
        args = [source if arg == str(Path(entry.file).resolve()) else arg for arg in args]
        result.append(CompileCommand(directory=str(directory), file=source, arguments=args))
    if not result:
        raise RuntimeError(f"No compiler commands captured in {raw}")
    write_json(destination, result)
    print(f"Wrote {len(result)} compiler commands to {destination}", flush=True)
