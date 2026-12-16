"""Inspect a Cortex-M image and export its reset-rooted code with Ghidra."""

import fcntl
import hashlib
import re
import sys
from pathlib import Path
from typing import Annotated

import msgspec
import tyro
from rich.console import Console
from rich.table import Table

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import ROOT, run, write_json

HERE = Path(__file__).resolve().parent
STATE = HERE / ".state/mcu"


class Literal(msgspec.Struct):
    offset: int
    value: int


class Text(msgspec.Struct):
    offset: int
    value: str


class Inspection(msgspec.Struct):
    sha256: str
    size: int
    load_address: int
    stack_pointer: int
    reset_handler: int
    vectors: list[int]
    mmio_literals: list[Literal]
    strings: list[Text]


def inspect_image(data: bytes, load_address: int) -> Inspection:
    """Validate the vector boundary and index potential literals without executing bytes."""
    if len(data) < 0xC0:
        raise ValueError("Image is too short for the Cortex-M vector table")
    vectors = [int.from_bytes(data[index : index + 4], "little") for index in range(0, 0xAC, 4)]
    stack, reset = vectors[:2]
    if not 0x20000000 < stack <= 0x20010000 or stack % 4:
        raise ValueError("Initial stack pointer is outside the expected SRAM window")
    if not reset & 1 or not load_address + 0xAC <= reset & ~1 < load_address + len(data):
        raise ValueError("Reset vector is not a Thumb entry within this application image")
    entry = (reset & ~1) - load_address
    if data[entry : entry + 12] != bytes.fromhex("104880471048804710480047"):
        raise ValueError("Link address does not select the expected HT32 reset veneer")
    literals: list[Literal] = []
    for offset in range(0, len(data) - 3, 4):
        value = int.from_bytes(data[offset : offset + 4], "little")
        if value % 4 == 0 and (
            0x40000000 <= value < 0x40100000
            or 0x48000000 <= value < 0x48010000
            or 0x50000000 <= value < 0x50010000
            or 0xE000E000 <= value < 0xE0010000
        ):
            literals.append(Literal(offset, value))
    strings = [
        Text(match.start(), match.group().decode("ascii"))
        for match in re.finditer(rb"[ -~]{5,}", data)
    ]
    return Inspection(
        hashlib.sha256(data).hexdigest(),
        len(data),
        load_address,
        stack,
        reset,
        vectors,
        literals,
        strings,
    )


def analyze(image: Annotated[Path, tyro.conf.Positional], *, load_address: int) -> None:
    """Index a Cortex-M image and export reset/interrupt-rooted functions and instructions.

    Args:
        load_address: Address of the image's vector table, in decimal.
    """
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "run.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("Another MCU inspection is running") from error
        _analyze(image, load_address)


def _analyze(image: Path, load_address: int) -> None:
    outputs = [STATE / "instructions.txt", STATE / "functions.c", STATE / "complete.txt"]
    for output in [*outputs, STATE / "inspection.json"]:
        output.unlink(missing_ok=True)
    image = image.resolve(strict=True)
    data = image.read_bytes()
    inspection = inspect_image(data, load_address)
    snapshot = STATE / "image.bin"
    snapshot.write_bytes(data)
    temporary = ROOT / ".tmp/ghidra"
    temporary.mkdir(parents=True, exist_ok=True)
    run(
        [
            "ghidra-analyzeHeadless",
            STATE,
            "fan-mcu",
            "-noanalysis",
            "-import",
            snapshot,
            "-loader",
            "BinaryLoader",
            "-loader-baseAddr",
            hex(load_address),
            "-processor",
            "ARM:LE:32:Cortex",
            "-cspec",
            "default",
            "-scriptPath",
            HERE / "scripts",
            "-postScript",
            "InspectMcu.java",
            STATE,
            "-deleteProject",
            "-analysisTimeoutPerFile",
            "120",
            "-log",
            STATE / "ghidra.log",
            "-scriptlog",
            STATE / "script.log",
        ],
        env={
            "JAVA_TOOL_OPTIONS": f"-Duser.home={temporary} -Djava.io.tmpdir={temporary}",
            "XDG_CACHE_HOME": str(ROOT / ".tmp/cache"),
        },
        log=STATE / "analyze.log",
    )
    if any(not output.is_file() or output.stat().st_size == 0 for output in outputs):
        raise RuntimeError(f"Ghidra did not export MCU code; inspect {STATE / 'analyze.log'}")
    write_json(STATE / "inspection.json", inspection)
    table = Table("Image", "Initial SP", "Reset", "Size", box=None)
    table.add_row(
        image.name,
        f"0x{inspection.stack_pointer:08x}",
        f"0x{inspection.reset_handler & ~1:08x}",
        f"{inspection.size:,}",
    )
    Console().print(table)
    addresses = Table("Potential MMIO literal", "Image offsets", box=None)
    for value in sorted({literal.value for literal in inspection.mmio_literals}):
        offsets = [
            f"0x{literal.offset:x}"
            for literal in inspection.mmio_literals
            if literal.value == value
        ]
        addresses.add_row(f"0x{value:08x}", ", ".join(offsets))
    Console().print(addresses)
    Console().print(f"Analysis: {STATE}", style="dim")


if __name__ == "__main__":
    tyro.cli(analyze)
