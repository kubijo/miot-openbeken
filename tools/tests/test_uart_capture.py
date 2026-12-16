from pathlib import Path

from matplotlib import colors, image
from vcd.common import Timescale, TimescaleUnit
from waveforms.chart import BACKGROUND, draw, steps
from waveforms.uart import (
    Line,
    Report,
    Run,
    append_runs,
    decode,
    power_restored,
    read_vcd,
    timescale,
    write_vcd,
)

RATE = 4e6
BIT = RATE / 115_200


def waveform(data: bytes, bit: int = 0) -> bytes:
    levels = [1] * 20
    for byte in data:
        levels += [0, *(byte >> n & 1 for n in range(8)), 1]
    levels += [1] * 20
    samples = bytearray()
    for index, level in enumerate(levels):
        samples += bytes([level << bit]) * (round((index + 1) * BIT) - len(samples))
    return bytes(samples)


def encoded(samples: bytes, chunk: int = 777) -> list[Run]:
    runs: list[Run] = []
    for start in range(0, len(samples), chunk):
        append_runs(runs, samples[start : start + chunk])
    return runs


def test_runs_are_lossless_across_chunks() -> None:
    samples = waveform(b"get_down\r")
    runs = encoded(samples)
    assert b"".join(bytes([run.value]) * run.count for run in runs) == samples


def test_vcd_round_trip_keeps_every_sample(tmp_path: Path) -> None:
    rx = waveform(b"get_down\r")
    tx = waveform(b"down none\r", bit=1)
    length = min(len(rx), len(tx))
    runs = encoded(bytes(a | b for a, b in zip(rx[:length], tx[:length], strict=True)))
    path = tmp_path / "capture.vcd"
    write_vcd(path, ["WIFI_RXD", "WIFI_TXD"], RATE, runs)
    assert read_vcd(path, ["WIFI_RXD", "WIFI_TXD"], RATE) == runs
    assert read_vcd(path, ["WIFI_TXD"], RATE) == encoded(bytes(b >> 1 for b in tx[:length]))


def test_vcd_tick_is_the_coarsest_standard_one_within_a_sample() -> None:
    assert timescale(4e6) == Timescale(100, TimescaleUnit.nanosecond)
    assert timescale(1e6) == Timescale(1, TimescaleUnit.microsecond)
    assert timescale(100e6) == Timescale(10, TimescaleUnit.nanosecond)


def test_decodes_cr_terminated_lines_on_the_selected_input() -> None:
    channel = decode(encoded(waveform(b"get_down\rdown none\r", bit=2)), 2, "MCU_TX", RATE)
    assert [line.text for line in channel.lines] == ["get_down", "down none"]
    assert channel.lines[0] == Line(round(20 * BIT) / RATE, "get_down")
    assert channel.framing_errors == channel.glitches == 0


def test_marks_an_unfinished_line() -> None:
    channel = decode(encoded(waveform(b"net")), 0, "WIFI_RXD", RATE)
    assert [line.text for line in channel.lines] == ["net [no CR]"]


def test_counts_a_missing_stop_bit_and_a_glitch() -> None:
    low = bytes([1]) * 400 + bytes([0]) * 800 + bytes([1]) * 400
    assert decode(encoded(low), 0, "WIFI_RXD", RATE).framing_errors == 1
    spike = bytes([1]) * 400 + bytes([0]) * 3 + bytes([1]) * 800
    channel = decode(encoded(spike), 0, "WIFI_RXD", RATE)
    assert (channel.glitches, channel.bytes_decoded) == (1, 0)


def test_power_is_restored_only_after_an_off_period() -> None:
    powered = encoded(waveform(b"get_down\r") * 20)
    off = [Run(round(RATE / 5), 0)]
    spike = [Run(round(RATE / 1_000), 1)]
    assert not power_restored(powered, RATE)
    assert not power_restored(powered + off + spike, RATE)
    assert power_restored(powered + off + [Run(round(RATE / 50), 1)], RATE)


def test_power_detection_ignores_edges_on_other_inputs() -> None:
    off = [Run(round(RATE / 20), value) for value in (0, 2, 0)]
    on = [Run(round(RATE / 150), value) for value in (1, 3)]
    assert power_restored(off + on, RATE)


def test_chart_steps_follow_one_input_within_the_window() -> None:
    runs = [Run(40, 0), Run(1, 1), Run(1, 2), Run(38, 1)]
    assert steps(runs, 0, 0, 80) == ([0, 40, 41, 42, 80], [0, 1, 0, 1, 1])
    assert steps(runs, 0, 41, 60) == ([41, 42, 60], [0, 1, 1])
    assert steps(runs, 1, 30, 50) == ([30, 41, 42, 50], [0, 1, 0, 0])


def test_charts_are_drawn_on_the_dark_background(tmp_path: Path) -> None:
    runs = encoded(waveform(b"net\r"))
    report = Report("dark", "", RATE, 0.0, 0, 0, [decode(runs, 0, "WIFI_RXD", RATE)])
    output = tmp_path / "overview.png"
    draw(report, runs, output, rare=True)
    corner = [round(float(value) * 255) for value in image.imread(output)[0, 0, :3]]
    expected = [round(value * 255) for value in colors.to_rgb(BACKGROUND)]
    assert corner == expected, "the chart's corner pixel is not the dark background"


def test_an_idle_or_empty_line_decodes_to_nothing() -> None:
    assert decode(encoded(bytes([1]) * 5_000), 0, "WIFI_RXD", RATE).bytes_decoded == 0
    assert decode([], 0, "WIFI_RXD", RATE).edges == 0
