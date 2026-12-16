"""Pause one selected UART write before delivery, with bounded release and teardown."""

import time
from pathlib import Path
from typing import Annotated, Literal

import msgspec
from common import write_json

from devices.xiaomi.fan_p45.renode.properties import PropertyId


class GateRelease(msgspec.Struct, forbid_unknown_fields=True):
    id: Annotated[str, msgspec.Meta(pattern=r"^[a-f0-9]{32}$")]


class GateRequest(GateRelease):
    property_id: PropertyId
    value: Annotated[str, msgspec.Meta(pattern=r"^(true|false|-?[0-9]+)$")]

    @property
    def command(self) -> str:
        return f"down set_properties {self.property_id.service} {self.property_id.property} {self.value}"


class GateEvent(msgspec.Struct):
    id: str
    command: str
    phase: Literal["held", "released"]
    monotonic_ns: int
    milliseconds: int


def hold_write(directory: Path, reply: str, milliseconds: int) -> float:
    """Return the wall-clock pause; neither firmware clock advances while held."""
    request_path = directory / "write-gate.json"
    if not request_path.exists():
        return 0
    request = msgspec.json.decode(request_path.read_bytes(), type=GateRequest)
    if reply != request.command:
        return 0
    request_path.unlink()
    started = time.monotonic()

    def record(phase: Literal["held", "released"]) -> None:
        event = GateEvent(request.id, reply, phase, time.monotonic_ns(), milliseconds)
        with (directory / "write-gate-events.jsonl").open("ab") as trace:
            _ = trace.write(msgspec.json.encode(event) + b"\n")
        write_json(directory / f"write-gate-{phase}.json", event)

    record("held")
    release = directory / "write-gate-release.json"
    while True:
        if (directory / "stop").exists():
            raise RuntimeError("Lab stopped while a UART write was held")
        if time.monotonic() - started >= 30:
            raise TimeoutError("UART write gate was not released within 30 seconds")
        if release.exists():
            receipt = msgspec.json.decode(release.read_bytes(), type=GateRelease)
            if receipt.id == request.id:
                release.unlink()
                record("released")
                return time.monotonic() - started
        time.sleep(0.02)
