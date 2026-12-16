"""Draw a saved capture as a timing chart."""

# matplotlib 3.11.2's stubs leave **kwargs unannotated, e.g. Figure.savefig in figure.pyi.
# pyright: reportUnknownMemberType=false

import math
from pathlib import Path
from typing import Annotated, Literal

import tyro
from matplotlib import style
from matplotlib.axes import Axes
from matplotlib.figure import Figure
from rich.console import Console
from waveforms.uart import Line, Report, Run, load

CONSOLE = Console()
BACKGROUND = "#1e1e1e"
DARK = (
    "dark_background",
    {"figure.facecolor": BACKGROUND, "axes.facecolor": BACKGROUND, "savefig.facecolor": BACKGROUND},
)
TRACE = "#4f8f88"


def steps(runs: list[Run], bit: int, first: int, last: int) -> tuple[list[int], list[int]]:
    """Return the sample positions and levels of one input's changes within first..last."""
    positions: list[int] = []
    levels: list[int] = []
    position = 0
    for run in runs:
        start, position = position, position + run.count
        if position <= first:
            continue
        if start >= last:
            break
        level = run.value >> bit & 1
        if not levels or level != levels[-1]:
            positions.append(max(start, first))
            levels.append(level)
    positions.append(last)
    levels.append(levels[-1])
    return positions, levels


ROW_HEIGHT = 0.32


def label(
    axes: Axes,
    lines: list[Line],
    window: tuple[float, float],
    char_seconds: float,
    rows: int,
    *,
    rare: bool,
) -> None:
    """Place each label in the lowest row where it fits."""
    start, end = window
    free = [start] * rows
    last_seen: dict[str, float] = {}
    for line in lines:
        text = line.text.strip()[:48]
        seen = last_seen.get(text, -math.inf)
        last_seen[text] = line.seconds
        if rare and line.seconds - seen < (end - start) / 20:
            continue
        row = next((row for row, after in enumerate(free) if line.seconds >= after), None)
        if not text or not start <= line.seconds < end or row is None:
            continue
        y = 1.12 + ROW_HEIGHT * row
        axes.text(line.seconds, y, text, fontsize=7, family="monospace", clip_on=True)
        free[row] = line.seconds + char_seconds * (len(text) + 1)


def sample_window(
    report: Report, runs: list[Run], start: float, end: float | None
) -> tuple[int, int]:
    """Return the first and past-the-end sample of a window, clamped to the capture."""
    total = sum(run.count for run in runs)
    first = round(start * report.rate_hz)
    last = min(total, round(end * report.rate_hz)) if end is not None else total
    if last <= first:
        raise ValueError("The window holds no samples")
    return first, last


@style.context(list(DARK))
def draw(
    report: Report,
    runs: list[Run],
    output: Path,
    start: float = 0.0,
    end: float | None = None,
    *,
    rare: bool = False,
) -> None:
    """Draw a time window as a timing chart.

    With rare, skip labels whose text recurred on the channel within a twentieth of the window,
    so periodic polls don't hide one-off messages, and stack labels in three rows.
    """
    rate = report.rate_hz
    first, last = sample_window(report, runs, start, end)
    start, end = first / rate, last / rate
    rows = 3 if rare else 1
    height = (0.8 + ROW_HEIGHT * (rows - 1)) * len(report.channels) + 0.6
    figure = Figure(figsize=(16, height), layout="constrained")
    # A 7 pt monospace character spans about 1/200 of the plot's width.
    char_seconds = (end - start) / 200
    shared: Axes | None = None
    for bit, channel in enumerate(report.channels):
        axes = figure.add_subplot(len(report.channels), 1, bit + 1, sharex=shared)
        shared = shared or axes
        positions, levels = steps(runs, bit, first, last)
        axes.step([p / rate for p in positions], levels, where="post", linewidth=0.8, color=TRACE)
        label(axes, channel.lines, (start, end), char_seconds, rows, rare=rare)
        axes.set_ylim(-0.2, 1.6 + ROW_HEIGHT * (rows - 1))
        axes.set_yticks([])
        axes.set_ylabel(channel.name, rotation=0, ha="right", va="center", fontweight="bold")
        axes.spines[["top", "right", "left"]].set_visible(False)
        axes.label_outer()
    if shared:
        shared.set_xlim(start, end)
    figure.supxlabel("Capture time (s)")
    figure.savefig(output, dpi=110)


def chart(
    directory: Annotated[Path, tyro.conf.Positional],
    start: float = 0.0,
    end: float | None = None,
    image: Literal["png", "svg"] = "png",
    *,
    overview: bool = False,
) -> None:
    """Write chart-<start>-<end>.<image> beside a capture's report.

    Args:
        directory: Capture directory under private/captures.
        start: Window start, in capture seconds.
        end: Window end, in capture seconds; defaults to the end of the capture.
        image: Output format.
        overview: Redraw the capture's overview.png instead, as the capture itself does.
    """
    if overview and (start or end is not None or image != "png"):
        raise ValueError("--overview always draws the whole capture as overview.png")
    report, runs = load(directory)
    if overview:
        output = directory / "overview.png"
        draw(report, runs, output, rare=True)
        CONSOLE.print(f"Saved {output}", soft_wrap=True)
        return
    first, last = sample_window(report, runs, start, end)
    output = directory / f"chart-{first / report.rate_hz:g}-{last / report.rate_hz:g}.{image}"
    draw(report, runs, output, start, end)
    CONSOLE.print(f"Saved {output}", soft_wrap=True)


if __name__ == "__main__":
    tyro.cli(chart)
