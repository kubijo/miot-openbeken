"""Keep subprocess diagnostics complete in logs and compact in the terminal."""

import io
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from rich.console import Console

from tools import common


def process_running(pid: int) -> bool:
    try:
        # Killed orphans may briefly remain zombies awaiting the host's reaper.
        return Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z"
    except FileNotFoundError, ProcessLookupError:
        return False


@pytest.mark.parametrize("parent_exits", [False, True])
def test_bounded_command_cleans_up_the_entire_process_group(
    tmp_path: Path, parent_exits: bool
) -> None:
    pid_file = tmp_path / "child.pid"
    command = [sys.executable, Path(__file__).parent / "fixtures/process_tree.py"]
    environment = {
        "PROCESS_TREE_PARENT": "1",
        "PROCESS_TREE_EXIT": str(int(parent_exits)),
        "PROCESS_TREE_PID": str(pid_file),
    }
    started = time.monotonic()
    if parent_exits:
        common.run(command, env=environment, log=tmp_path / "child.log", timeout=1)
    else:
        with pytest.raises(common.CommandTimeoutError, match="wall-clock budget"):
            common.run(command, env=environment, log=tmp_path / "child.log", timeout=1)
    assert time.monotonic() - started < 3
    child_pid = int(pid_file.read_text())
    until = time.monotonic() + 1
    while process_running(child_pid) and time.monotonic() < until:
        time.sleep(0.01)
    assert not process_running(child_pid)


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan")])
def test_invalid_process_budget_is_rejected(timeout: float) -> None:
    with pytest.raises(ValueError, match="finite and positive"):
        common.run(["unreachable"], timeout=timeout)


@pytest.mark.parametrize("interrupt", ["keyboard", "sigterm"])
def test_bounded_process_cleans_up_on_interruption(tmp_path: Path, interrupt: str) -> None:
    pid_file = tmp_path / "child.pid"
    previous_handler = signal.getsignal(signal.SIGTERM)
    environment = os.environ | {
        "PROCESS_TREE_PARENT": "1",
        "PROCESS_TREE_EXIT": "0",
        "PROCESS_TREE_PID": str(pid_file),
    }
    command = [sys.executable, str(Path(__file__).parent / "fixtures/process_tree.py")]
    process: subprocess.Popen[str] | None = None
    with (
        pytest.raises((KeyboardInterrupt, SystemExit)),
        common.managed_process(
            command, cwd=tmp_path, env=environment, capture=True, timeout=2, label="Interrupt child"
        ) as managed,
    ):
        process = managed
        until = time.monotonic() + 1
        while not pid_file.exists() and time.monotonic() < until:
            time.sleep(0.01)
        assert pid_file.exists()
        if interrupt == "keyboard":
            raise KeyboardInterrupt
        # Prove the temporary handler is present before signaling the test process.
        assert signal.getsignal(signal.SIGTERM) != previous_handler
        os.kill(os.getpid(), signal.SIGTERM)
    assert process is not None and process.poll() is not None
    child_pid = int(pid_file.read_text())
    until = time.monotonic() + 1
    while process_running(child_pid) and time.monotonic() < until:
        time.sleep(0.01)
    assert not process_running(child_pid)
    assert signal.getsignal(signal.SIGTERM) == previous_handler


def test_watchdog_start_failure_still_cleans_up_launched_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid_file = tmp_path / "child.pid"
    previous_handler = signal.getsignal(signal.SIGTERM)

    def failed_start(_timer: object) -> None:
        until = time.monotonic() + 1
        while not pid_file.exists() and time.monotonic() < until:
            time.sleep(0.01)
        assert pid_file.exists()
        raise RuntimeError("watchdog unavailable")

    monkeypatch.setattr(common.Timer, "start", failed_start)
    with pytest.raises(RuntimeError, match="watchdog unavailable"):
        common.run(
            [sys.executable, Path(__file__).parent / "fixtures/process_tree.py"],
            env={
                "PROCESS_TREE_PARENT": "1",
                "PROCESS_TREE_EXIT": "0",
                "PROCESS_TREE_PID": str(pid_file),
            },
            log=tmp_path / "child.log",
            timeout=1,
        )
    child_pid = int(pid_file.read_text())
    until = time.monotonic() + 1
    while process_running(child_pid) and time.monotonic() < until:
        time.sleep(0.01)
    assert not process_running(child_pid)
    assert signal.getsignal(signal.SIGTERM) == previous_handler


@pytest.mark.parametrize("exit_code", [0, 7])
def test_logged_command_keeps_arguments_and_output_out_of_normal_display(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exit_code: int
) -> None:
    terminal = io.StringIO()
    monkeypatch.setattr(common, "CONSOLE", Console(file=terminal, width=100))
    script = tmp_path / "child.py"
    script.write_text(
        f"import sys\nprint('child output [literal]')\nraise SystemExit({exit_code})\n"
    )
    argument = "argument containing spaces"
    command = [sys.executable, str(script), argument]
    log = tmp_path / "child.log"
    if exit_code:
        with pytest.raises(subprocess.CalledProcessError) as raised:
            common.run(command, log=log, label="Check child")
        assert raised.value.returncode == exit_code
        assert raised.value.cmd == command
        assert argument not in str(raised.value)
        assert "child output [literal]" in terminal.getvalue()
        assert "Last log lines" in terminal.getvalue()
    else:
        common.run(command, log=log, label="Check child")
        assert "child output" not in terminal.getvalue()
    assert "Check child" in terminal.getvalue()
    assert argument not in terminal.getvalue()
    assert shlex.join(command) in log.read_text()
    assert "child output [literal]" in log.read_text()


@pytest.mark.parametrize("width", [60, 100])
def test_subprocess_launch_failure_retains_log_location(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, width: int
) -> None:
    terminal = io.StringIO()
    monkeypatch.setattr(common, "CONSOLE", Console(file=terminal, width=width))
    log = tmp_path / "missing.log"
    with pytest.raises(FileNotFoundError):
        common.run([tmp_path / "missing-executable"], log=log, label="Missing tool")
    assert "Missing tool" in terminal.getvalue()
    assert log.name in terminal.getvalue()
    assert "missing-executable" in log.read_text()
