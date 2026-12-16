"""Check that a flashed module's HTTP replies arrive whole, one at a time and in parallel."""

# matplotlib 3.11.2's stubs leave **kwargs unannotated, e.g. Figure.savefig in figure.pyi.
# pyright: reportUnknownMemberType=false

import statistics
import sys
import time
from collections import Counter
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

import httpx
import msgspec
import tyro
from matplotlib import style
from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter
from rich.table import Table

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import CONSOLE, show_path, write_json
from waveforms.chart import DARK

STATE = Path(__file__).resolve().parent / ".state/device"
# A fixed reply with no side effects and nothing private, so every byte can be compared.
PATH = "/cm?cmnd=Prefix1"
EXPECTED = b'{"Prefix1":"cmnd"}'

type Outcome = Literal["whole", "incomplete", "refused"]


class Sample(msgspec.Struct):
    index: int
    parallel: bool
    started: float
    elapsed: float
    outcome: Outcome
    status: int | None
    received: int
    error: str | None


class Report(msgspec.Struct):
    host: str
    path: str
    expected: int
    samples: list[Sample]


class PollSample(msgspec.Struct):
    client: int
    started: float
    elapsed: float
    outcome: Outcome
    status: int | None
    received: int
    error: str | None


class PollReport(msgspec.Struct):
    label: str
    host: str
    path: str
    build: str
    clients: int
    interval: float
    duration: float
    samples: list[PollSample]


class Info(msgspec.Struct):
    build: str


class Summary(msgspec.Struct):
    label: str
    build: str
    requests: int
    incomplete: int
    refused: int
    median_ms: float
    p99_ms: float
    max_ms: float


def fetch(host: str, index: int, origin: float, timeout: float, *, parallel: bool) -> Sample:
    started = time.monotonic()
    try:
        # a fresh connection per request, so each one takes a new socket on the module
        response = httpx.get(f"http://{host}{PATH}", timeout=timeout)
    except httpx.HTTPError as error:
        elapsed = time.monotonic() - started
        # a reply that never left the buffer reaches httpx as a disconnect without a response
        outcome: Outcome = (
            "incomplete" if isinstance(error, httpx.RemoteProtocolError) else "refused"
        )
        return Sample(
            index,
            parallel,
            started - origin,
            elapsed,
            outcome,
            None,
            0,
            f"{type(error).__name__}: {error}",
        )
    elapsed = time.monotonic() - started
    whole = response.status_code == 200 and response.content == EXPECTED
    return Sample(
        index,
        parallel,
        started - origin,
        elapsed,
        "whole" if whole else "incomplete",
        response.status_code,
        len(response.content),
        None,
    )


COLOURS: dict[Outcome, str] = {
    "whole": "#4f8f88",
    "incomplete": "#e06c75",
    "refused": "#d19a66",
}


def plot(axes: Axes, samples: Sequence[Sample | PollSample]) -> None:
    for outcome, colour in COLOURS.items():
        chosen = [sample for sample in samples if sample.outcome == outcome]
        axes.scatter(
            [sample.started for sample in chosen],
            [sample.elapsed * 1000 for sample in chosen],
            s=10,
            color=colour,
            label=f"{outcome} ({len(chosen)})",
        )
    axes.set_ylabel("request duration (ms)")
    axes.set_yscale("log")
    axes.yaxis.set_major_locator(LogLocator(subs=(1, 2, 5)))
    axes.yaxis.set_major_formatter(FuncFormatter(milliseconds))
    axes.yaxis.set_minor_formatter(NullFormatter())
    axes.legend(loc="upper left", bbox_to_anchor=(1.01, 1), borderaxespad=0)


def milliseconds(value: float, _position: int | None) -> str:
    return f"{value:,.0f}".replace(",", " ")


@style.context(list(DARK))
def draw(samples: Sequence[Sample | PollSample], output: Path) -> None:
    figure = Figure(figsize=(12, 5))
    axes = figure.subplots()
    plot(axes, samples)
    axes.set_xlabel("time since start (s)")
    figure.tight_layout()
    figure.savefig(output, dpi=120)


def burst(
    host: Annotated[str, tyro.conf.Positional],
    sequential: int = 200,
    parallel: int = 20,
    rounds: int = 5,
    timeout: float = 5.0,
) -> None:
    """Send sequential requests, then rounds of parallel ones, and compare each reply byte for byte.

    A short body or a close without any response is the failure: the reply stayed in the module's buffer.
    Refused, reset, and timed-out connections count apart; parallel load can exhaust the module's sockets.

    Args:
        host: Module address on the home network.
        sequential: Requests sent one after another.
        parallel: Requests in flight at once per round.
        rounds: Parallel rounds, sent after the sequential requests.
        timeout: Seconds before a request counts as refused.
    """
    directory = STATE / f"{datetime.now():%Y%m%d-%H%M%S}-burst"
    directory.mkdir(parents=True)
    origin = time.monotonic()

    def fetch_parallel(index: int) -> Sample:
        return fetch(host, index, origin, timeout, parallel=True)

    samples = [fetch(host, index, origin, timeout, parallel=False) for index in range(sequential)]
    with ThreadPoolExecutor(max_workers=parallel) as pool:
        for round_index in range(rounds):
            first = sequential + round_index * parallel
            samples += pool.map(fetch_parallel, range(first, first + parallel))

    write_json(directory / "burst.json", Report(host, PATH, len(EXPECTED), samples))
    draw(samples, directory / "burst.png")

    table = Table("load", "whole", "incomplete", "refused", "slowest")
    for label, is_parallel in (("sequential", False), ("parallel", True)):
        chosen = [sample for sample in samples if sample.parallel == is_parallel]
        counts = Counter(sample.outcome for sample in chosen)
        slowest = max((sample.elapsed for sample in chosen), default=0.0)
        table.add_row(
            label,
            str(counts["whole"]),
            f"[red]{counts['incomplete']}[/]" if counts["incomplete"] else "0",
            f"[yellow]{counts['refused']}[/]" if counts["refused"] else "0",
            f"{slowest * 1000:.0f} ms",
        )
    CONSOLE.print(table)
    show_path("Results", directory / "burst.json")
    show_path("Chart", directory / "burst.png")
    if any(sample.outcome == "incomplete" for sample in samples):
        raise SystemExit(1)


def fetch_json(host: str, path: str, client: int, origin: float, timeout: float) -> PollSample:
    """Fetch a JSON reply; one that fails to parse was cut short.

    Bodies are not compared, since pin states can change between polls.
    """
    started = time.monotonic()
    try:
        response = httpx.get(f"http://{host}{path}", timeout=timeout)
    except httpx.HTTPError as error:
        outcome: Outcome = (
            "incomplete" if isinstance(error, httpx.RemoteProtocolError) else "refused"
        )
        return PollSample(
            client,
            started - origin,
            time.monotonic() - started,
            outcome,
            None,
            0,
            f"{type(error).__name__}: {error}",
        )
    elapsed = time.monotonic() - started
    try:
        _ = msgspec.json.decode(response.content)
        whole = response.status_code == 200
    except msgspec.DecodeError:
        whole = False
    return PollSample(
        client,
        started - origin,
        elapsed,
        "whole" if whole else "incomplete",
        response.status_code,
        len(response.content),
        None,
    )


def summarize(report: PollReport) -> Summary:
    durations = sorted(sample.elapsed * 1000 for sample in report.samples)
    counts = Counter(sample.outcome for sample in report.samples)
    return Summary(
        report.label,
        report.build,
        len(durations),
        counts["incomplete"],
        counts["refused"],
        statistics.median(durations),
        statistics.quantiles(durations, n=100, method="inclusive")[98]
        if len(durations) > 1
        else durations[-1],
        durations[-1],
    )


def summary_table(summaries: Sequence[Summary]) -> Table:
    table = Table("build", "requests", "incomplete", "refused", "median", "p99", "slowest")
    for summary in summaries:
        table.add_row(
            summary.label,
            str(summary.requests),
            f"[red]{summary.incomplete}[/]" if summary.incomplete else "0",
            f"[yellow]{summary.refused}[/]" if summary.refused else "0",
            f"{summary.median_ms:.0f} ms",
            f"{summary.p99_ms:.0f} ms",
            f"{summary.max_ms:.0f} ms",
        )
    return table


def poll(
    host: Annotated[str, tyro.conf.Positional],
    label: str,
    path: str = "/api/pins",
    clients: int = 2,
    interval: float = 1.0,
    duration: float = 420.0,
    timeout: float = 5.0,
) -> None:
    """Poll a JSON reply from several clients at once, as browser tabs polling a page do.

    Each client starts its next request on its own schedule, so replies overlap the way independent pollers do.
    The firmware build is read from /api/info and kept with the samples.

    Args:
        host: Module address on the home network.
        label: Name for this run in charts and tables, such as the heap size and batching setting.
        path: JSON endpoint without side effects; /api/pins carries pin roles and channels, nothing private.
        clients: Pollers running at once.
        interval: Seconds between one client's request starts; a slower reply delays only its own next one.
        duration: Seconds to keep polling.
        timeout: Seconds before a request counts as refused.
    """
    build = msgspec.json.decode(
        httpx.get(f"http://{host}/api/info", timeout=timeout).content, type=Info
    ).build
    CONSOLE.print(f"Polling {path} on {build}")
    directory = STATE / f"{datetime.now():%Y%m%d-%H%M%S}-poll"
    directory.mkdir(parents=True)
    origin = time.monotonic()

    def client_loop(client: int) -> list[PollSample]:
        samples: list[PollSample] = []
        start = origin + client * interval / clients
        while start - origin < duration:
            time.sleep(max(0.0, start - time.monotonic()))
            samples.append(fetch_json(host, path, client, origin, timeout))
            start = max(start + interval, time.monotonic())
        return samples

    with ThreadPoolExecutor(max_workers=clients) as pool:
        samples = sorted(
            (sample for batch in pool.map(client_loop, range(clients)) for sample in batch),
            key=lambda sample: sample.started,
        )

    report = PollReport(label, host, path, build, clients, interval, duration, samples)
    write_json(directory / "poll.json", report)
    draw(samples, directory / "poll.png")
    CONSOLE.print(summary_table([summarize(report)]))
    show_path("Results", directory / "poll.json")
    show_path("Chart", directory / "poll.png")


@style.context(list(DARK))
def compare(
    runs: Annotated[tuple[Path, ...], tyro.conf.Positional],
    title: str = "",
) -> None:
    """Chart poll runs one above another on shared axes, and tabulate them.

    Args:
        runs: Directories written by poll, in the order to show them.
        title: Chart title; defaults to the polled path, client count and interval.
    """
    reports = [
        msgspec.json.decode((run / "poll.json").read_bytes(), type=PollReport) for run in runs
    ]
    if not reports:
        raise ValueError("Name at least one poll run")
    summaries = [summarize(report) for report in reports]
    directory = STATE / f"{datetime.now():%Y%m%d-%H%M%S}-compare"
    directory.mkdir(parents=True)

    figure = Figure(figsize=(12, 3 * len(reports)))
    panels = figure.subplots(len(reports), 1, sharex=True, sharey=True, squeeze=False)[:, 0]
    for axes, report, summary in zip(panels, reports, summaries, strict=True):
        plot(axes, report.samples)
        axes.set_title(
            f"{report.label}: median {summary.median_ms:.0f} ms, p99 {summary.p99_ms:.0f} ms, "
            f"slowest {summary.max_ms:.0f} ms",
            loc="left",
        )
    panels[-1].set_xlabel("time since start (s)")
    first = reports[0]
    figure.suptitle(
        title or f"{first.path} polled by {first.clients} clients, each every {first.interval:g} s",
        x=0.01,
        ha="left",
    )
    figure.tight_layout()
    figure.savefig(directory / "compare.png", dpi=120)
    write_json(directory / "compare.json", summaries)
    CONSOLE.print(summary_table(summaries))
    show_path("Summary", directory / "compare.json")
    show_path("Chart", directory / "compare.png")


if __name__ == "__main__":
    tyro.extras.subcommand_cli_from_dict({"burst": burst, "poll": poll, "compare": compare})
