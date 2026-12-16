"""Passing individual steps cannot hide an incomplete or failed lab run."""

import signal
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path
from typing import Never

import manage as manager
import msgspec
import pytest
from checks import checked_report, exchanges
from manage import Session, compose_env, new_session, stop_bridge
from manage import check as check_lab


class ServiceCPU(msgspec.Struct):
    cpuset: str
    cpu_shares: int


class Services(msgspec.Struct):
    broker: ServiceCPU
    homeassistant: ServiceCPU


class ComposeCPU(msgspec.Struct):
    services: Services


def test_lab_services_share_two_available_cpus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manager, "STATE", tmp_path)

    def available_cpus(_pid: int) -> set[int]:
        return {3, 5, 6}

    monkeypatch.setattr(manager.os, "sched_getaffinity", available_cpus)
    session = new_session(tmp_path / "session", 1234, 5678)
    assert compose_env(session)["LAB_CPUSET"] == "3,5"

    def changed_cpus(_pid: int) -> set[int]:
        return {0, 1}

    monkeypatch.setattr(manager.os, "sched_getaffinity", changed_cpus)
    assert compose_env(session)["LAB_CPUSET"] == "3,5"
    config = msgspec.yaml.decode(
        (Path(__file__).parents[1] / "home-assistant/compose.yaml").read_bytes(), type=ComposeCPU
    )
    for service in (config.services.broker, config.services.homeassistant):
        assert service.cpuset == "${LAB_CPUSET}"
        assert service.cpu_shares < 1024


def test_session_survives_moving_the_lab_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = tmp_path / "before"
    monkeypatch.setattr(manager, "STATE", before)
    _ = new_session(before / "session", 1_234, 5_678)
    after = before.rename(tmp_path / "after")
    monkeypatch.setattr(manager, "STATE", after)
    assert manager.load(after / "session").path == (after / "session").resolve()


def test_session_cannot_point_outside_the_lab_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manager, "STATE", tmp_path / "state")
    with pytest.raises(ValueError, match="must stay beneath"):
        _ = Session("xiaomi-fans-ha-test", "../outside", 1_234, 5_678).path


def test_termination_unwinds_lab_cleanup_and_restores_handler(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manager, "STATE", tmp_path)
    stopped: list[Session] = []
    ports = iter((1234, 5678))
    monkeypatch.setattr(manager, "free_port", lambda: next(ports))
    previous_handler = signal.getsignal(signal.SIGTERM)

    def interrupted(_session: Session) -> Never:
        assert signal.getsignal(signal.SIGTERM) is manager.interrupt_check
        signal.raise_signal(signal.SIGTERM)
        raise AssertionError("SIGTERM did not interrupt the check")

    monkeypatch.setattr(manager, "start", interrupted)
    monkeypatch.setattr(manager, "stop", stopped.append)
    with pytest.raises(SystemExit) as error:
        check_lab()
    assert error.value.code == 128 + signal.SIGTERM
    assert len(stopped) == 1
    assert signal.getsignal(signal.SIGTERM) == previous_handler


@pytest.mark.parametrize("leader_alive", [True, False])
def test_stubborn_bridge_is_killed_and_reaped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, leader_alive: bool
) -> None:
    monkeypatch.setattr(manager, "STATE", tmp_path)
    session = new_session(tmp_path / "session", 1234, 5678)
    session.bridge_pid = 123
    alive = True
    signals: list[int] = []
    reaped: list[int] = []
    clock = iter((0.0, 16.0))

    def kill_group(pid: int, signum: int) -> None:
        nonlocal alive
        assert pid == 123
        signals.append(signum)
        if signum == signal.SIGKILL:
            alive = False

    def wait_for(predicate: Callable[[], bool], _description: str, _timeout: float) -> None:
        if not predicate():
            raise TimeoutError("Bridge ignored termination")

    def reap(pid: int, _options: int) -> tuple[int, int]:
        reaped.append(pid)
        return pid, 0

    def bridge_alive(_session: Session) -> bool:
        return alive

    def supervisor_alive(_session: Session) -> bool:
        return leader_alive

    monkeypatch.setattr(manager, "bridge_group_alive", bridge_alive)
    monkeypatch.setattr(manager, "bridge_alive", supervisor_alive)
    monkeypatch.setattr(manager.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(manager.os, "killpg", kill_group)
    monkeypatch.setattr(manager.os, "waitpid", reap)
    monkeypatch.setattr(manager, "wait_for", wait_for)
    stop_bridge(session)
    monkeypatch.undo()
    assert signals == [signal.SIGTERM, signal.SIGKILL]
    assert reaped == [123]
    assert session.bridge_pid == 0


def test_orphan_group_requires_matching_session_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manager, "STATE", tmp_path)
    session = new_session(tmp_path / "session", 1234, 5678)
    session.bridge_pid = 123
    process = tmp_path / "proc/456"
    process.mkdir(parents=True)

    def proc_path(value: str | Path) -> Path:
        return tmp_path / "proc" if value == "/proc" else Path(value)

    def group(_pid: int) -> int:
        return 123

    monkeypatch.setattr(manager, "Path", proc_path)
    monkeypatch.setattr(manager.os, "getpgid", group)
    (process / "environ").write_bytes(b"XIAOMI_FANS_LAB_SESSION=other\0")
    assert not manager.bridge_group_alive(session)
    marker = f"XIAOMI_FANS_LAB_SESSION={tmp_path / 'session'}".encode()
    (process / "environ").write_bytes(marker + b"\0")
    assert manager.bridge_group_alive(session)


def test_live_trace_defers_an_unfinished_record(tmp_path: Path) -> None:
    path = tmp_path / "exchanges.jsonl"
    complete = b'{"milliseconds":1000,"received":"get_down","sent":"down none"}'
    path.write_bytes(complete + b'\n{"milliseconds":2000')
    assert msgspec.json.encode(exchanges(path)) == b"[" + complete + b"]"
    path.write_bytes(path.read_bytes() + b',"received":"net","sent":"local"}\n')
    assert len(exchanges(path)) == 2


@pytest.mark.parametrize(
    "record",
    [b"invalid", b'{"milliseconds":"wrong","received":"net","sent":"local"}'],
)
def test_live_trace_rejects_invalid_complete_records(tmp_path: Path, record: bytes) -> None:
    path = tmp_path / "exchanges.jsonl"
    path.write_bytes(record + b"\n")
    with pytest.raises(msgspec.DecodeError):
        exchanges(path)


def report() -> ET.Element:
    root = ET.Element("robot")
    suite = ET.SubElement(root, "suite")
    test = ET.SubElement(suite, "test", name="Serve The Real Driver And Stock MCU")
    ET.SubElement(test, "status", status="PASS")
    ET.SubElement(suite, "status", status="PASS")
    ET.SubElement(ET.SubElement(root, "statistics"), "suite")
    return root


def test_complete_lab_report() -> None:
    checked_report(ET.tostring(report()))


@pytest.mark.parametrize(
    "case",
    [
        "test-fail",
        "suite-fail",
        "skip",
        "duplicate-test",
        "duplicate-status",
        "missing-status",
        "wrong-name",
        "wrong-root",
    ],
)
def test_incomplete_lab_report_cannot_publish_success(case: str) -> None:
    root = report()
    suite = root[0]
    test = suite[0]
    if case == "test-fail":
        test[0].set("status", "FAIL")
    elif case == "suite-fail":
        suite[1].set("status", "FAIL")
    elif case == "skip":
        test[0].set("status", "SKIP")
    elif case == "duplicate-test":
        suite.append(test)
    elif case == "duplicate-status":
        test.append(test[0])
    elif case == "missing-status":
        test.remove(test[0])
    elif case == "wrong-name":
        test.set("name", "Unrelated passing test")
    else:
        root.tag = "unrelated"
    with pytest.raises(ValueError):
        checked_report(ET.tostring(root))
