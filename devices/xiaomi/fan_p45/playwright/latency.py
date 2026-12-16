"""Measure confirmed MCU state reaching the rendered Home Assistant fan dashboard."""

import re
import time
import uuid
from collections.abc import Callable
from pathlib import Path

import msgspec
from api import API, Credentials
from checks import exchanges, observed_network
from common import CONSOLE, write_json
from dashboard import discover
from manage import Session, compose, wait_for
from openbeken.network import Monitor
from playwright.sync_api import Page, expect, sync_playwright
from rich.table import Table
from runtime import browser_binary
from timing import Measurement, correlate, notification_matches
from verify import Confirmed, fresh_read
from verify import expect as expect_state

from devices.xiaomi.fan_p45.renode.properties import PropertyId
from devices.xiaomi.fan_p45.renode.stimulus import ButtonRelease, ButtonRequest


class Observation(msgspec.Struct):
    chromium: str
    version: str
    passed: list[str]


def show_measurements(path: Path) -> None:
    samples = msgspec.json.decode(path.read_bytes(), type=list[Measurement])
    table = Table(title="Observed elapsed time from command or button release (ms)")
    for column in ("Action", "MCU confirmation", "MQTT receipt", "Visible HA tile"):
        table.add_column(column, justify="left" if column == "Action" else "right")
    for sample in samples:
        table.add_row(
            sample.name,
            f"{sample.elapsed_ms(sample.confirmation.monotonic_ns):.1f}",
            f"{sample.elapsed_ms(sample.publication.monotonic_ns):.1f}",
            f"{sample.elapsed_ms(sample.rendered_ns):.1f}",
        )
    CONSOLE.print(table)
    CONSOLE.print(
        "UI observations include polling; the timer row starts at notification receipt.",
        style="dim",
    )


def dashboard(page: Page, session: Session) -> None:
    credentials = msgspec.json.decode(
        (session.path / "credentials.json").read_bytes(), type=Credentials
    )
    response = page.goto(session.url + "/fan-control/fan")
    if response is None or not response.ok:
        raise RuntimeError("Home Assistant dashboard did not load")
    page.locator('input[name="username"]').fill(credentials.username)
    page.locator('input[name="password"]').fill(credentials.password)
    page.get_by_role("button", name="Log in", exact=True).click()
    expect(page.locator("hui-tile-card")).to_contain_text("Tower fan")


def released(session: Session, request: ButtonRequest) -> ButtonRelease:
    path = session.path / "button-release.json"

    def ready() -> bool:
        return (
            path.exists()
            and msgspec.json.decode(path.read_bytes(), type=ButtonRelease).id == request.id
        )

    wait_for(ready, "MCU power button was not pressed and released", 15)
    receipt = msgspec.json.decode(path.read_bytes(), type=ButtonRelease)
    if not 400 <= receipt.released_milliseconds - receipt.pressed_milliseconds <= 1000:
        raise AssertionError("Power-button hold escaped its virtual-time bound")
    return receipt


def verify(session: Session, api: API, output: Path) -> Observation:
    binary = browser_binary()
    controls = discover(api)
    trace = session.path / "exchanges.jsonl"
    samples: list[Measurement] = []
    passed: list[str] = []
    observer = Monitor(session.mqtt_port, client_id="ha-latency")
    try:
        wait_for(
            lambda: observed_network(session.path, "cloud", announcement=False),
            "MCU did not enter cloud state with the local broker",
        )
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=str(binary), timeout=20_000)
            try:
                context = browser.new_context(
                    locale="en-US", viewport={"width": 1280, "height": 900}
                )
                context.set_default_timeout(15_000)
                context.tracing.start(screenshots=True, snapshots=True, sources=True)
                page = context.new_page()
                try:
                    dashboard(page, session)
                    tile = page.locator("hui-tile-card").locator("ha-tile-info")
                    expect(tile).to_contain_text("Off")

                    def measure(
                        name: str,
                        trigger_ns: int,
                        key: PropertyId,
                        value: str,
                        matches: Callable[[Confirmed], bool],
                        *,
                        command_required: bool,
                    ) -> None:
                        # This is an observation upper bound: it includes Playwright's polling.
                        rendered_ns = time.monotonic_ns()
                        wait_for(
                            lambda: any(
                                item.monotonic_ns >= trigger_ns
                                and item.topic == "miot-lab/miot/fan/get"
                                and not item.retained
                                and matches(msgspec.json.decode(item.payload, type=Confirmed))
                                for item in observer.snapshot()
                            ),
                            "No matching live MQTT publication",
                            10,
                        )
                        sample = correlate(
                            name,
                            trigger_ns,
                            exchanges(trace),
                            observer.snapshot(),
                            rendered_ns,
                            key,
                            value,
                            lambda payload: matches(msgspec.json.decode(payload, type=Confirmed)),
                            command_required=command_required,
                        )
                        samples.append(sample)
                        write_json(output / "latency.json", samples)
                        _ = page.screenshot(path=output / f"sample-{len(samples)}.png")

                    power = PropertyId(service=2, property=1)
                    speed_key = PropertyId(service=2, property=5)
                    started = time.monotonic_ns()
                    api.service("fan", "turn_on", controls.fan.entity_id)
                    expect(tile).not_to_contain_text("Off")
                    measure(
                        "Power on",
                        started,
                        power,
                        "true",
                        lambda state: state.power,
                        command_required=True,
                    )
                    for speed in (37, 58, 73):
                        started = time.monotonic_ns()
                        api.service(
                            "fan", "set_percentage", controls.fan.entity_id, percentage=speed
                        )
                        expect(tile).to_contain_text(re.compile(rf"\b{speed}\s*%"))
                        measure(
                            f"Speed {speed}%",
                            started,
                            speed_key,
                            str(speed),
                            lambda state, target=speed: state.speed == target,
                            command_required=True,
                        )
                        fresh_read(observer, trace, 2, 5, str(speed))
                    passed.append(
                        "HA commands reach MCU confirmation, MQTT, and the rendered dashboard"
                    )

                    for enabled in (False, True):
                        request = ButtonRequest(uuid.uuid4().hex)
                        write_json(session.path / "button-request.json", request)
                        release = released(session, request)
                        if enabled:
                            expect(tile).not_to_contain_text("Off")
                        else:
                            expect(tile).to_contain_text("Off")
                        measure(
                            f"Button {'on' if enabled else 'off'}",
                            release.monotonic_ns,
                            power,
                            "true" if enabled else "false",
                            lambda state, target=enabled: state.power == target,
                            command_required=False,
                        )
                        fresh_read(observer, trace, 2, 1, "true" if enabled else "false")
                    passed.append("GPIO button changes notify HA and update the rendered fan tile")

                    disconnected = time.monotonic_ns()
                    compose(session, "stop", "broker", label="Stop MQTT broker")
                    wait_for(
                        lambda: observed_network(session.path, "local", disconnected),
                        "MCU did not apply local state after broker loss",
                    )
                    expect(tile).to_contain_text("Unavailable")
                    reconnected = time.monotonic_ns()
                    compose(session, "start", "broker", label="Restart MQTT broker")
                    wait_for(
                        lambda: observed_network(session.path, "cloud", reconnected),
                        "MCU did not apply cloud state after broker recovery",
                        60,
                    )
                    expect_state(
                        api, controls.fan, lambda state: state.state == "on", "Recovered fan", 60
                    )
                    expect(tile).not_to_contain_text("Unavailable")
                    fresh_read(observer, trace, 2, 1, "true")
                    passed.append(
                        "Broker loss/recovery announcements change the MCU enum before a later net query"
                    )
                    _ = page.screenshot(path=output / "recovered.png")

                    baseline = len(exchanges(trace))
                    api.service("number", "set_value", controls.timer.entity_id, value=1)
                    expect(tile).to_contain_text("Off", timeout=180_000)
                    recorded = exchanges(trace)[baseline:]
                    armed = next(
                        item for item in recorded if item.sent == "down set_properties 12 2 1"
                    )
                    expired = next(
                        item for item in recorded if notification_matches(item, power, "false")
                    )
                    if not 58_000 <= expired.milliseconds - armed.milliseconds <= 70_000:
                        raise AssertionError("Power-off notification missed the MCU timer deadline")
                    measure(
                        "Timer notification",
                        expired.monotonic_ns,
                        power,
                        "false",
                        lambda state: not state.power,
                        command_required=False,
                    )
                    fresh_read(observer, trace, 2, 1, "false")
                    _ = page.screenshot(path=output / "timer-expired.png")
                    passed.append("MCU timer expiry notifies MQTT and the rendered fan tile")
                finally:
                    try:
                        try:
                            _ = page.screenshot(path=output / "last-page.png")
                        finally:
                            context.tracing.stop(path=output / "trace.zip")
                    finally:
                        context.close()
                return Observation(str(binary), browser.version, passed)
            finally:
                browser.close()
    finally:
        write_json(output / "mqtt-messages.json", observer.snapshot())
        observer.close()
