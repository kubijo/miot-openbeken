"""Validate independent UART and Robot evidence for the HA lab."""

import xml.etree.ElementTree as ET
from pathlib import Path

import msgspec
from renode.trace import Exchange

from devices.xiaomi.fan_p45.renode.stimulus import NetworkObservation, NetworkState


def observed_network(
    directory: Path, state: NetworkState, after_ns: int = 0, *, announcement: bool = True
) -> bool:
    path = directory / "network-events.jsonl"
    if not path.exists():
        return False
    records = [
        msgspec.json.decode(line, type=NetworkObservation)
        for line in path.read_bytes().split(b"\n")[:-1]
    ]
    return any(
        item.state == state
        and item.sent_ns > after_ns
        and (not announcement or item.source == "announcement")
        for item in records
    )


def exchanges(path: Path) -> list[Exchange]:
    """Read complete trace records while the bridge may still be appending."""
    lines = path.read_bytes().split(b"\n")[:-1]
    return [msgspec.json.decode(line, type=Exchange) for line in lines]


def confirmed_read(
    exchanges: list[Exchange], siid: int, piid: int, value: str, requested: str | None = None
) -> bool:
    """Require a fresh read result, following the write when one is specified."""
    wrote = requested is None
    reading = False
    for exchange in exchanges:
        if (
            requested is not None
            and exchange.sent == f"down set_properties {siid} {piid} {requested}"
        ):
            wrote = True
        if wrote and exchange.sent == f"down get_properties {siid} {piid}":
            reading = True
        if (
            reading
            and exchange.received == f"result {siid} {piid} 0 {value}"
            and exchange.sent == "ok"
        ):
            return True
    return False


def checked_report(data: bytes) -> None:
    root = ET.fromstring(data)
    tests = list(root.iter("test"))
    suites = [suite for top in root.findall("suite") for suite in top.iter("suite")]
    if root.tag != "robot" or len(tests) != 1 or not suites:
        raise ValueError("Expected the complete stock-MCU bridge report")
    if tests[0].get("name") != "Serve The Real Driver And Stock MCU":
        raise ValueError("Unexpected stock-MCU bridge test")
    for node in [*tests, *suites]:
        statuses = node.findall("status")
        if len(statuses) != 1 or statuses[0].get("status") != "PASS":
            raise ValueError("Stock-MCU bridge test or suite teardown did not pass")
