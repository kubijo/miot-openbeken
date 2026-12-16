"""Manage the isolated Home Assistant, MQTT, and stock-MCU integration lab."""

import fcntl
import hashlib
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Generator
from contextlib import contextmanager, suppress
from pathlib import Path
from types import FrameType
from typing import Annotated, Never

import httpx
import msgspec
import tyro
from rich.table import Table

_root = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(_root), str(_root / "tools")]
from common import CONSOLE, ROOT, run, show_path, write_json
from openbeken.manage import STATE as BUILD_STATE
from openbeken.manage import PeerBuild, build_peer, peer_tools_digest, source_digest

from devices.xiaomi.fan_p45.device import IMAGE
from devices.xiaomi.fan_p45.renode.mcu import validate_image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import API
from provenance import freeze, load_manifest

HERE = Path(__file__).resolve().parent
STATE = HERE / ".state"
BINARY = BUILD_STATE / "host-normal/miot-peer"
INPUTS = HERE.relative_to(ROOT)


class Session(msgspec.Struct):
    project: str
    directory: str
    ha_port: Annotated[int, msgspec.Meta(ge=1, le=65535)]
    mqtt_port: Annotated[int, msgspec.Meta(ge=1, le=65535)]
    bridge_pid: int = 0
    cpu_ids: list[Annotated[int, msgspec.Meta(ge=0)]] = msgspec.field(default_factory=list)

    @property
    def cpuset(self) -> str:
        if not 1 <= len(self.cpu_ids) <= 2 or len(set(self.cpu_ids)) != len(self.cpu_ids):
            raise ValueError("A lab session requires one or two distinct CPUs")
        return ",".join(str(cpu) for cpu in self.cpu_ids)

    @property
    def path(self) -> Path:
        path = (STATE / self.directory).resolve()
        if not path.is_relative_to(STATE.resolve()) or path == STATE.resolve():
            raise ValueError("Lab data must stay beneath its state directory")
        if not self.project.startswith("xiaomi-fans-ha-"):
            raise ValueError("Unexpected Compose project")
        return path

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.ha_port}"

    def save(self) -> None:
        write_json(self.path / "session.json", self)


def load(directory: Path) -> Session:
    session = msgspec.json.decode((directory / "session.json").read_bytes(), type=Session)
    if session.path != directory.resolve():
        raise ValueError("Session metadata points to another directory")
    if not session.cpu_ids:
        session.cpu_ids = sorted(os.sched_getaffinity(0))[:2]
        session.save()
    _ = session.cpuset
    return session


@contextmanager
def session_lock(directory: Path) -> Generator[None]:
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "operation.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def new_session(directory: Path, ha_port: int, mqtt_port: int) -> Session:
    if ha_port == mqtt_port or not 1 <= ha_port <= 65535 or not 1 <= mqtt_port <= 65535:
        raise ValueError("Use two distinct TCP ports between 1 and 65535")
    tag = hashlib.sha256(str(directory.resolve()).encode()).hexdigest()[:12]
    session = Session(
        f"xiaomi-fans-ha-{tag}",
        str(directory.resolve().relative_to(STATE.resolve())),
        ha_port,
        mqtt_port,
        cpu_ids=sorted(os.sched_getaffinity(0))[:2],
    )
    session.path.mkdir(parents=True, exist_ok=True, mode=0o700)
    session.path.chmod(0o700)
    for name in ("ha", "broker", "results"):
        (session.path / name).mkdir(parents=True, exist_ok=True)
    session.save()
    return session


def compose_args(session: Session, *args: str) -> list[str]:
    frozen = session.path / "inputs" / INPUTS / "compose.yaml"
    return [
        "docker",
        "--context",
        "default",
        "compose",
        "--file",
        str(frozen if frozen.is_file() else HERE / "compose.yaml"),
        *(
            ("--file", str(override))
            if (override := session.path / "compose.override.yaml").is_file()
            else ()
        ),
        "--project-name",
        session.project,
        *args,
    ]


def compose_env(session: Session) -> dict[str, str]:
    return {
        "LAB_STATE": str(session.path),
        "LAB_UID": str(os.getuid()),
        "LAB_GID": str(os.getgid()),
        "LAB_HA_PORT": str(session.ha_port),
        "LAB_MQTT_PORT": str(session.mqtt_port),
        "LAB_CPUSET": session.cpuset,
    }


def compose(session: Session, *args: str, label: str, timeout: float = 120) -> None:
    run(
        compose_args(session, *args),
        env=compose_env(session),
        log=session.path / "compose.log",
        label=label,
        timeout=timeout,
    )


def wait_for(predicate: Callable[[], bool], description: str, timeout: float = 40) -> None:
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        if predicate():
            return
        time.sleep(0.2)
    raise TimeoutError(description)


def bridge_alive(session: Session) -> bool:
    if session.bridge_pid <= 0:
        return False
    try:
        command = Path(f"/proc/{session.bridge_pid}/cmdline").read_bytes()
        return (
            str(Path(__file__).resolve()).encode() in command
            and str(session.path).encode() in command
        )
    except OSError:
        return False


def bridge_group_alive(session: Session) -> bool:
    """Identify our descendants even after the process-group leader exits."""
    if session.bridge_pid <= 0:
        return False
    marker = f"XIAOMI_FANS_LAB_SESSION={session.path}".encode()
    for process in Path("/proc").glob("[0-9]*"):
        try:
            if os.getpgid(int(process.name)) == session.bridge_pid and marker in (
                process / "environ"
            ).read_bytes().split(b"\0"):
                return True
        except OSError:
            continue
    return False


def ensure_build() -> None:
    receipt = BINARY.with_name("peer-build.json")
    if receipt.is_file():
        build = msgspec.json.decode(receipt.read_bytes(), type=PeerBuild)
        if (
            build.source_sha256 == source_digest()
            and build.harness_sha256 == peer_tools_digest()
            and BINARY.is_file()
            and build.binary_sha256 == hashlib.sha256(BINARY.read_bytes()).hexdigest()
        ):
            return
    build_peer()


def start(session: Session) -> API:
    ensure_build()
    if bridge_alive(session):
        load_manifest(session.path).verify(session.path)
    else:
        freeze(session.path)
        frozen_config = session.path / "inputs" / INPUTS / "configuration.yaml"
        shutil.copyfile(frozen_config, session.path / "ha/configuration.yaml")
    compose(session, "up", "--detach", label="Start private Home Assistant and MQTT")
    api = API(session.url, session.path)
    process: subprocess.Popen[bytes] | None = None
    try:
        api.wait_ready()
        api.authenticate()
        api.configure()
        if not bridge_alive(session):
            for marker in (
                "stop",
                "ready",
                "bridge-finished",
                "kill-host",
                "restart-host",
                "host-stopped",
                "host-restarted",
                "button-request.json",
                "button-release.json",
                "write-gate.json",
                "write-gate-release.json",
                "write-gate-held.json",
                "write-gate-released.json",
            ):
                (session.path / marker).unlink(missing_ok=True)
            with (session.path / "bridge-process.log").open("ab") as log:
                process = subprocess.Popen(
                    [
                        "nice",
                        "--adjustment=10",
                        "taskset",
                        "--cpu-list",
                        session.cpuset,
                        sys.executable,
                        str(Path(__file__).resolve()),
                        "serve",
                        str(session.path),
                    ],
                    cwd=session.path,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    env=os.environ | {"XIAOMI_FANS_LAB_SESSION": str(session.path)},
                    start_new_session=True,
                )
            session.bridge_pid = process.pid
            session.save()
        wait_for(
            lambda: (
                (session.path / "ready").is_file()
                or (process is not None and process.poll() is not None)
            ),
            "MCU bridge did not start",
            timeout=120,
        )
        if not bridge_alive(session):
            raise RuntimeError("MCU bridge exited; see bridge-process.log and bridge.log")
        from dashboard import install

        install(api)
        CONSOLE.print("[green]✓[/green] Home Assistant configured; stock-MCU bridge running")
        return api
    except BaseException:
        api.close()
        raise


def stop_bridge(session: Session) -> None:
    if session.bridge_pid <= 0:
        return
    if bridge_group_alive(session):
        try:
            (session.path / "stop").touch()
            until = time.monotonic() + 15
            while bridge_group_alive(session) and time.monotonic() < until:
                time.sleep(0.2)
            if bridge_group_alive(session):
                with suppress(ProcessLookupError):
                    os.killpg(session.bridge_pid, signal.SIGTERM)
                with suppress(TimeoutError):
                    wait_for(
                        lambda: not bridge_group_alive(session), "MCU bridge did not terminate", 10
                    )
        finally:
            # The supervisor may exit before its emulator descendants.
            with suppress(ProcessLookupError):
                os.killpg(session.bridge_pid, signal.SIGKILL)
        wait_for(lambda: not bridge_group_alive(session), "MCU bridge survived SIGKILL", 5)
    with suppress(ChildProcessError):
        os.waitpid(session.bridge_pid, os.WNOHANG)
    session.bridge_pid = 0
    session.save()


def capture_logs(session: Session) -> None:
    with (session.path / "services.log").open("w") as log:
        subprocess.run(
            compose_args(session, "logs", "--no-color"),
            env=os.environ | compose_env(session),
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=10,
        )


def stop(session: Session) -> None:
    try:
        stop_bridge(session)
    finally:
        try:
            capture_logs(session)
        finally:
            compose(
                session,
                "down",
                "--remove-orphans",
                "--timeout",
                "5",
                label="Stop private lab services",
                timeout=30,
            )


def serve(directory: Annotated[Path, tyro.conf.Positional]) -> None:
    """Run the persistent bridge subprocess; managed by the lab lifecycle."""
    session = load(directory)
    frozen = session.path / "inputs"
    image = frozen / IMAGE.relative_to(ROOT)
    validate_image(image.read_bytes())
    config = session.path / "renode.config"
    config.write_bytes((frozen / "config/renode.ini").read_bytes())
    command: list[str | Path] = [
        "renode-test",
        "--results-dir",
        session.path / "results",
        "--renode-config",
        config,
        "--test-timeout",
        "12 hours",
        "--save-logs",
        "always",
        "--keep-renode-output",
        "--variable",
        f"IMAGE:{image}",
        "--variable",
        f"HOST:{frozen / 'miot-peer'}",
        "--variable",
        f"PORT:{session.mqtt_port}",
        "--variable",
        f"SESSION:{session.path}",
        frozen / INPUTS / "bridge.robot",
    ]
    environment = {
        "XIAOMI_FANS_ROOT": str(ROOT),
        "DOTNET_EnableDiagnostics": "0",
        "DOTNET_PROCESSOR_COUNT": "2",
        "DOTNET_CLI_HOME": str(ROOT / ".tmp/dotnet"),
        "XDG_CACHE_HOME": str(ROOT / ".tmp/cache"),
        "XDG_CONFIG_HOME": str(ROOT / ".tmp/config"),
        "PYTHONPATH": os.pathsep.join((str(frozen), str(frozen / "tools"), str(frozen / INPUTS))),
    }
    run(
        command,
        cwd=session.path,
        env=environment,
        log=session.path / "bridge.log",
        label="Serve real MQTT and stock MCU",
    )
    (session.path / "bridge-finished").touch()


def up(ha_port: int = 18_123, mqtt_port: int = 11_883) -> None:
    directory = STATE / "interactive"
    with session_lock(directory):
        session = (
            load(directory)
            if (directory / "session.json").is_file()
            else new_session(directory, ha_port, mqtt_port)
        )
        try:
            api = start(session)
            api.close()
        except BaseException:
            stop(session)
            raise
        CONSOLE.print(f"[bold]Home Assistant[/bold]  {session.url}")
        CONSOLE.print(f"[bold]Fan controls[/bold]    {session.url}/fan-control/fan")
        show_path("Login", session.path / "credentials.json")


def down() -> None:
    directory = STATE / "interactive"
    with session_lock(directory):
        if (directory / "session.json").is_file():
            stop(load(directory))


def reset() -> None:
    directory = STATE / "interactive"
    with session_lock(directory):
        if (directory / "session.json").is_file():
            stop(load(directory))
        for child in directory.iterdir():
            if child.name == "operation.lock":
                continue
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
    CONSOLE.print("Removed the interactive lab state.")


def status() -> None:
    directory = STATE / "interactive"
    if not (directory / "session.json").is_file():
        CONSOLE.print("Interactive lab has not been created.")
        return
    session = load(directory)
    table = Table("Component", "Status")
    table.add_row("Home Assistant", session.url)
    try:
        with socket.create_connection(("127.0.0.1", session.mqtt_port), timeout=1):
            table.add_row("MQTT", "[green]ready[/green]")
    except OSError:
        table.add_row("MQTT", "[red]unreachable[/red]")
    table.add_row("MCU bridge", "running" if bridge_alive(session) else "stopped")
    api = API(session.url, session.path)
    try:
        api.authenticate()
        for entity in api.entities():
            if entity.platform == "mqtt" and entity.entity_id.startswith(
                ("fan.", "select.", "number.")
            ):
                state = api.state(entity.entity_id)
                table.add_row(entity.entity_id, state.state)
    except httpx.HTTPError, RuntimeError, OSError:
        table.add_row("HA API", "[red]unreachable[/red]")
    finally:
        api.close()
    CONSOLE.print(table)
    show_path("Login", session.path / "credentials.json")
    show_path("Reports", session.path / "results")


def logs() -> None:
    session = load(STATE / "interactive")
    capture_logs(session)
    for name in ("services.log", "bridge.log", "peer/host.log"):
        show_path(name, session.path / name)


def interrupt_check(signum: int, _frame: FrameType | None) -> Never:
    raise SystemExit(128 + signum)


def check() -> None:
    # A timeout supervisor sends SIGTERM; unwind _check's normal lab teardown.
    previous_handler = signal.signal(signal.SIGTERM, interrupt_check)
    try:
        with session_lock(STATE / "checks"):
            _check()
    finally:
        _ = signal.signal(signal.SIGTERM, previous_handler)


def _check() -> None:
    from verify import verify

    evidence_path = STATE / "evidence.json"
    evidence_path.unlink(missing_ok=True)
    directory = STATE / "checks" / uuid.uuid4().hex[:12]
    with session_lock(directory):
        session = new_session(directory, free_port(), free_port())
        api: API | None = None
        try:
            api = start(session)
            evidence = verify(session, api)
        finally:
            if api is not None:
                api.close()
            stop(session)
        write_json(session.path / "evidence.json", evidence)
        write_json(evidence_path, evidence)
        show_path("Evidence", evidence_path)


if __name__ == "__main__":
    tyro.extras.subcommand_cli_from_dict(
        {
            "up": up,
            "down": down,
            "status": status,
            "logs": logs,
            "reset": reset,
            "check": check,
            "serve": serve,
        },
        description=__doc__,
    )
