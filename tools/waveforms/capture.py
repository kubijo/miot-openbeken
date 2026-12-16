"""Record the fan board's UART lines passively with the Digital Discovery."""

import ctypes
import os
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Annotated, cast

import tyro
from rich.console import Console
from rich.table import Table
from waveforms.chart import draw
from waveforms.uart import Report, Run, append_runs, decode, power_restored, save

CAPTURES = Path(__file__).resolve().parents[2] / "private/captures"
RECORD_MODE, STOP_ON_CLOSE, ON_CLOSE, DONE = 3, 1, 4, 2
CONSOLE = Console()


class Analyser:
    def __init__(self) -> None:
        self.library = ctypes.CDLL(os.environ.get("DWF_LIBRARY", "libdwf.so"))
        # Loading libdwf 3.25.1 sets the process umask to 0, leaving captures world-writable.
        _ = os.umask(0o077)
        self.handle = ctypes.c_int()
        self.call("FDwfParamSet", ctypes.c_int(ON_CLOSE), ctypes.c_int(STOP_ON_CLOSE))
        self.call("FDwfDeviceOpen", ctypes.c_int(-1), ctypes.byref(self.handle))

    def call(self, name: str, *arguments: object) -> None:
        function = cast(Callable[..., int], getattr(self.library, name))
        if not function(*arguments):
            error = ctypes.create_string_buffer(512)
            _ = cast(Callable[..., int], self.library.FDwfGetLastErrorMsg)(error)
            raise RuntimeError(f"{name}: {error.value.decode(errors='replace')}")

    def digital_in(self, name: str, *arguments: object) -> None:
        self.call(f"FDwfDigitalIn{name}", self.handle, *arguments)

    def start(self, rate: float) -> float:
        clock = ctypes.c_double()
        self.digital_in("InternalClockInfo", ctypes.byref(clock))
        divider = round(clock.value / rate)
        self.digital_in("AcquisitionModeSet", ctypes.c_int(RECORD_MODE))
        self.digital_in("DividerSet", ctypes.c_uint(divider))
        self.digital_in("SampleFormatSet", ctypes.c_int(8))
        self.digital_in("TriggerPositionSet", ctypes.c_uint(0))
        self.digital_in("TriggerSourceSet", ctypes.c_ubyte(0))
        # Put DIN 0-7, rather than the DIO pins, in the low byte.
        self.digital_in("InputOrderSet", ctypes.c_int(0))
        self.digital_in("Configure", ctypes.c_int(1), ctypes.c_int(1))
        return clock.value / divider

    def read(self) -> tuple[bytes, int, int]:
        state = ctypes.c_ubyte()
        available, lost, corrupted = ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
        self.digital_in("Status", ctypes.c_int(1), ctypes.byref(state))
        self.digital_in(
            "StatusRecord", ctypes.byref(available), ctypes.byref(lost), ctypes.byref(corrupted)
        )
        if not available.value:
            if state.value == DONE:
                raise RuntimeError("The analyser stopped recording early")
            return b"", lost.value, corrupted.value
        buffer = (ctypes.c_ubyte * available.value)()
        self.digital_in("StatusData", buffer, ctypes.c_int(available.value))
        return bytes(buffer), lost.value, corrupted.value

    def close(self) -> None:
        self.call("FDwfDeviceClose", self.handle)


def show(report: Report) -> None:
    table = Table("Line", "Edges", "High", "Shortest pulse", "Bytes", "Framing errors", "Glitches")
    for channel in report.channels:
        pulse = channel.shortest_pulse_us
        table.add_row(
            channel.name,
            str(channel.edges),
            f"{channel.high_fraction:.1%}",
            "-" if pulse is None else f"{pulse:.2f} us",
            str(channel.bytes_decoded),
            str(channel.framing_errors),
            str(channel.glitches),
        )
    CONSOLE.print(table)
    lost, corrupted = report.samples_lost, report.samples_corrupted
    CONSOLE.print(f"{report.seconds:.1f} s; {lost} samples lost, {corrupted} corrupted")
    for channel in report.channels:
        CONSOLE.print(f"\n{channel.name}: {len(channel.lines)} lines", style="bold")
        for line in channel.lines[:40]:
            CONSOLE.print(f"  {line.seconds:9.4f}  {line.text}", markup=False)


def capture(
    label: Annotated[str, tyro.conf.Positional],
    seconds: float = 10.0,
    wait_for_power: float = 0.0,
    rate: float = 4e6,
    channels: tuple[str, ...] = ("WIFI_RXD", "WIFI_TXD", "MCU_TX", "MCU_RX"),
) -> None:
    """Record DIN inputs without driving any pin, then decode them as 115200 8N1.

    Args:
        label: What was done to the board; names the capture directory.
        channels: Names of the wired inputs, from DIN 0; DIN 0 must be WIFI_RXD for power detection.
        seconds: Recording length.
        wait_for_power: Wait up to this long for the board to turn off and on before timing the recording.
        rate: Samples per second.
    """
    if not 1 <= len(channels) <= 8:
        raise ValueError("Name between one and eight inputs")
    directory = CAPTURES / f"{datetime.now():%Y%m%d-%H%M%S}-{label}"
    if directory.exists():
        raise FileExistsError(f"{directory} already exists; wait a second or change the label")
    # Unwired inputs may float.
    wired = bytes(value & (1 << len(channels)) - 1 for value in range(256))
    runs: list[Run] = []
    total = lost = corrupted = 0
    analyser = Analyser()
    try:
        actual = analyser.start(rate)
        started = datetime.now().astimezone().isoformat()
        powered = not wait_for_power
        limit = round((wait_for_power or seconds) * actual)
        # A stalled stream yields no samples, so the sample limit alone cannot end the loop.
        deadline = time.monotonic() + wait_for_power + seconds + 10
        CONSOLE.print("Recording" if powered else "Waiting for board power")
        while total < limit:
            if time.monotonic() > deadline:
                raise RuntimeError("The analyser delivered too few samples in time")
            samples, missed, suspect = analyser.read()
            lost += missed
            corrupted += suspect
            if not samples:
                time.sleep(0.001)
                continue
            append_runs(runs, samples.translate(wired))
            total += len(samples)
            if not powered and power_restored(runs, actual):
                powered = True
                limit = total + round(seconds * actual)
                CONSOLE.print("Board power detected; recording")
        if not powered:
            raise RuntimeError("The board was not power-cycled in time")
    finally:
        analyser.close()
    decoded = [decode(runs, bit, name, actual) for bit, name in enumerate(channels)]
    report = Report(label, started, actual, total / actual, lost, corrupted, decoded)
    save(directory, report, runs)
    draw(report, runs, directory / "overview.png", rare=True)
    show(report)
    CONSOLE.print(f"\nSaved {directory}", soft_wrap=True)


if __name__ == "__main__":
    tyro.cli(capture)
