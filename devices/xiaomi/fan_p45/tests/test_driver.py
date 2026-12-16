"""A passing process alone must not produce stock-MCU driver evidence."""

import xml.etree.ElementTree as ET
from pathlib import Path

import msgspec
import pytest

from devices.xiaomi.fan_p45.renode.driver import EXPECTED, checked_report
from tools.renode.peer import Configuration, Peer


class ClockPeer(Peer):
    def __init__(self) -> None:
        super().__init__()
        self.requests: list[str] = []

    def request(self, text: str) -> str:
        self.requests.append(text)
        return ""


def test_host_clock_follows_mcu_time_without_double_counting() -> None:
    peer = ClockPeer()
    peer.peer_at_time(239.72771)
    peer.peer_at_time(439.75897)
    peer.peer_at_time(1439.75897)
    peer.peer_at_time(1439.75897)
    assert peer.requests == ["advance 239", "advance 200", "advance 1000", "advance 0"]
    assert peer.peer_clock_at_least(1)
    assert not peer.peer_clock_at_least(2)
    with pytest.raises(ValueError, match="backwards"):
        peer.peer_at_time(1000)


@pytest.mark.parametrize("seconds", [float("nan"), float("inf"), 1e308, -1.0])
def test_invalid_mcu_time_is_rejected(seconds: float) -> None:
    peer = ClockPeer()
    with pytest.raises(ValueError, match="virtual time"):
        peer.peer_at_time(seconds)
    assert not peer.requests


@pytest.mark.parametrize(
    "payload",
    [
        b'{"credentials":[false],"reboots":0,"access_points":0,"settings":"00","startup":null}',
        b'{"credentials":[false,false,false,1],"reboots":0,"access_points":0,"settings":"00","startup":null}',
        b'{"credentials":[false,false,false,false],"reboots":-1,"access_points":0,"settings":"00","startup":null}',
        b'{"credentials":[false,false,false,false],"reboots":0,"access_points":1.5,"settings":"00","startup":null}',
    ],
)
def test_malformed_configuration_cannot_be_state_evidence(payload: bytes) -> None:
    with pytest.raises(msgspec.ValidationError):
        _ = msgspec.json.decode(payload, type=Configuration)


def test_configuration_request_cannot_reuse_old_state() -> None:
    peer = ClockPeer()
    peer.configuration = Configuration([False] * 4, 1, 1, "00", "startup")
    with pytest.raises(AssertionError, match="did not return configuration"):
        peer.peer_configuration()
    assert peer.requests == ["configuration"]


def test_peer_cannot_create_outputs_outside_its_state(tmp_path: Path) -> None:
    state = tmp_path / "state"
    outside = tmp_path / "repository-root-output"
    with pytest.raises(ValueError, match="must stay beneath"):
        Peer(str(state)).start_peer("unused", str(outside))
    assert not outside.exists()


def test_peer_cannot_escape_state_through_a_symlink(tmp_path: Path) -> None:
    state = tmp_path / "state"
    state.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (state / "link").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="must stay beneath"):
        Peer(str(state)).start_peer("unused", str(state / "link/case"))
    assert not (outside / "case").exists()


def report() -> ET.Element:
    root = ET.Element("robot")
    suite = ET.SubElement(root, "suite", name="driver")
    for name in sorted(EXPECTED):
        test = ET.SubElement(suite, "test", name=name)
        ET.SubElement(test, "status", status="PASS")
    ET.SubElement(suite, "status", status="PASS")
    ET.SubElement(ET.SubElement(root, "statistics"), "suite")
    return root


def test_complete_report() -> None:
    assert checked_report(ET.tostring(report())) == sorted(EXPECTED)


@pytest.mark.parametrize("status", ["FAIL", "SKIP", "NOT RUN"])
def test_unexecuted_or_failed_check(status: str) -> None:
    root = report()
    element = root.find("suite/test/status")
    assert element is not None
    element.set("status", status)
    with pytest.raises(ValueError):
        checked_report(ET.tostring(root))


def test_partial_report() -> None:
    root = report()
    suite = root.find("suite")
    assert suite is not None
    suite.remove(suite[0])
    with pytest.raises(ValueError):
        checked_report(ET.tostring(root))


def test_duplicate_report() -> None:
    root = report()
    suite = root.find("suite")
    assert suite is not None
    suite.append(suite[0])
    with pytest.raises(ValueError):
        checked_report(ET.tostring(root))


def test_failed_suite() -> None:
    root = report()
    status = root.find("suite/status")
    assert status is not None
    status.set("status", "FAIL")
    with pytest.raises(ValueError):
        checked_report(ET.tostring(root))
