"""Store logic captures as VCD and recover UART bytes and lines from them."""

import math
import re
from bisect import bisect_right
from itertools import pairwise
from pathlib import Path

import msgspec
from vcd.common import Timescale, TimescaleUnit
from vcd.reader import TokenKind, tokenize
from vcd.writer import VCDWriter

REPEATS = re.compile(rb"(.)\1*", re.DOTALL)
UNIT_EXPONENTS = {
    TimescaleUnit.second: 0,
    TimescaleUnit.millisecond: -3,
    TimescaleUnit.microsecond: -6,
    TimescaleUnit.nanosecond: -9,
    TimescaleUnit.picosecond: -12,
}


class Run(msgspec.Struct):
    count: int
    value: int


class Line(msgspec.Struct, frozen=True):
    seconds: float
    text: str


class Channel(msgspec.Struct, frozen=True):
    name: str
    edges: int
    high_fraction: float
    shortest_pulse_us: float | None
    bytes_decoded: int
    framing_errors: int
    glitches: int
    lines: list[Line]


class Report(msgspec.Struct):
    label: str
    started: str
    rate_hz: float
    seconds: float
    samples_lost: int
    samples_corrupted: int
    channels: list[Channel]


def timescale(rate: float) -> Timescale:
    """Pick the coarsest VCD tick no longer than one sample, so sample positions survive."""
    exponent = math.floor(math.log10(1 / rate))
    unit_exponent = 3 * math.floor(exponent / 3)
    unit = next(unit for unit, value in UNIT_EXPONENTS.items() if value == unit_exponent)
    return Timescale(10 ** (exponent - unit_exponent), unit)


def tick_seconds(scale: Timescale) -> float:
    return scale.magnitude * 10.0 ** UNIT_EXPONENTS[scale.unit]


def write_vcd(path: Path, names: list[str], rate: float, runs: list[Run]) -> None:
    scale = timescale(rate)
    ticks_per_sample = 1 / (rate * tick_seconds(scale))
    with path.open("w") as file, VCDWriter(file, scale, version="tools/waveforms") as writer:
        wires = [
            writer.register_var("capture", name, "wire", 1, runs[0].value >> bit & 1)
            for bit, name in enumerate(names)
        ]
        position = runs[0].count
        for previous, run in pairwise(runs):
            changed = previous.value ^ run.value
            for bit, wire in enumerate(wires):
                if changed >> bit & 1:
                    writer.change(wire, round(position * ticks_per_sample), run.value >> bit & 1)
            position += run.count
        writer.close(round(position * ticks_per_sample))


def read_vcd(path: Path, names: list[str], rate: float) -> list[Run]:
    """Rebuild runs from a VCD, packing the named wires into bits in the order given."""
    bits: dict[str, int] = {}
    samples_per_tick = 0.0
    runs: list[Run] = []
    value = position = 0
    with path.open("rb") as file:
        for token in tokenize(file):
            if token.kind is TokenKind.TIMESCALE:
                samples_per_tick = tick_seconds(token.timescale) * rate
            elif token.kind is TokenKind.VAR and token.var.reference in names:
                bits[token.var.id_code] = names.index(token.var.reference)
            elif token.kind is TokenKind.CHANGE_TIME:
                now = round(token.time_change * samples_per_tick)
                if now > position:
                    append_run(runs, now - position, value)
                    position = now
            elif token.kind is TokenKind.CHANGE_SCALAR and token.scalar_change.id_code in bits:
                bit = bits[token.scalar_change.id_code]
                level = {"0": 0, "1": 1}[token.scalar_change.value]
                value = value & ~(1 << bit) | level << bit
    if len(bits) != len(names):
        raise ValueError(f"{path} lacks some of the wires {names}")
    return runs


def save(directory: Path, report: Report, runs: list[Run]) -> None:
    directory.mkdir(parents=True, mode=0o700)
    (directory / "report.json").write_bytes(msgspec.json.format(msgspec.json.encode(report)))
    names = [channel.name for channel in report.channels]
    write_vcd(directory / "capture.vcd", names, report.rate_hz, runs)


def load(directory: Path) -> tuple[Report, list[Run]]:
    report = msgspec.json.decode((directory / "report.json").read_bytes(), type=Report)
    names = [channel.name for channel in report.channels]
    return report, read_vcd(directory / "capture.vcd", names, report.rate_hz)


def append_run(runs: list[Run], count: int, value: int) -> None:
    if runs and runs[-1].value == value:
        runs[-1].count += count
    else:
        runs.append(Run(count, value))


def append_runs(runs: list[Run], samples: bytes) -> None:
    for match in REPEATS.finditer(samples):
        append_run(runs, match.end() - match.start(), match.group(1)[0])


def power_restored(runs: list[Run], rate: float, bit: int = 0) -> bool:
    """Report whether an idle-high line stayed low, as with power off, and then rose."""
    was_off = False
    length = 0
    for index, run in enumerate(runs):
        level = run.value >> bit & 1
        length = (
            length + run.count if index and level == runs[index - 1].value >> bit & 1 else run.count
        )
        # UART data holds the line low for at most nine bits, under 0.1 ms.
        if not level and length > rate / 10:
            was_off = True
        # Ten milliseconds high rules out noise on an unpowered line.
        elif level and was_off and length > rate / 100:
            return True
    return False


def _lines(received: list[tuple[int, int]], rate: float) -> list[Line]:
    lines: list[Line] = []
    start = 0
    pending = bytearray()
    for position, byte in received:
        if not pending:
            start = position
        if byte != 0x0D:
            pending.append(byte)
        if pending and byte == 0x0D:
            lines.append(Line(start / rate, pending.decode("ascii", "backslashreplace")))
            pending.clear()
    if pending:
        text = pending.decode("ascii", "backslashreplace")
        lines.append(Line(start / rate, f"{text} [no CR]"))
    return lines


def decode(runs: list[Run], bit: int, name: str, rate: float, baud: int = 115_200) -> Channel:
    """Decode one input as 8N1, idle high, sampling each bit at its centre."""
    positions: list[int] = []
    levels: list[int] = []
    total = high = 0
    for run in runs:
        level = run.value >> bit & 1
        if not levels or level != levels[-1]:
            positions.append(total)
            levels.append(level)
        total += run.count
        high += run.count * level
    width = rate / baud

    def level_at(position: float) -> int:
        return levels[bisect_right(positions, position) - 1]

    received: list[tuple[int, int]] = []
    errors = glitches = 0
    busy_until = 0.0
    for index, position in enumerate(positions):
        if index == 0 or levels[index] or position < busy_until:
            continue
        if position + 10 * width > total:
            break
        if level_at(position + width / 2):
            glitches += 1
            continue
        byte = sum(level_at(position + width * (1.5 + n)) << n for n in range(8))
        busy_until = position + width * 9.5
        if level_at(busy_until):
            received.append((position, byte))
        else:
            errors += 1
    pulses = [end - start for start, end in pairwise(positions[1:])]
    return Channel(
        name=name,
        edges=max(len(positions) - 1, 0),
        high_fraction=high / total if total else 0.0,
        shortest_pulse_us=min(pulses) / rate * 1e6 if pulses else None,
        bytes_decoded=len(received),
        framing_errors=errors,
        glitches=glitches,
        lines=_lines(received, rate),
    )
