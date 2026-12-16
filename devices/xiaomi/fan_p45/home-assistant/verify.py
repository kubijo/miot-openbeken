"""Exercise real Home Assistant services through the driver and stock MCU."""

import time
from collections.abc import Callable
from pathlib import Path

import msgspec
from api import API, APIError, Entity, State
from checks import checked_report, confirmed_read, exchanges, observed_network
from common import CONSOLE, ROOT, write_json
from dashboard import Controls, configuration, discover
from manage import BINARY, Session, compose, stop_bridge, wait_for
from openbeken.manage import peer_tools_digest, source_digest
from openbeken.network import Message, Monitor
from provenance import digest, load_manifest


class Device(msgspec.Struct):
    ids: list[str]


class Discovery(msgspec.Struct):
    uniq_id: str
    dev: Device
    stat_t: str
    cmd_t: str = ""
    ret: bool = False


class Confirmed(msgspec.Struct, forbid_unknown_fields=True):
    power: bool
    speed: int
    oscillation: bool
    angle: int
    mode: int
    profile: int
    preset: str
    s9: bool
    s10: bool
    s11: bool
    timer: int
    remaining: int


class Evidence(msgspec.Struct):
    source_sha256: str
    binary_sha256: str
    harness_sha256: str
    inputs_sha256: dict[str, str]
    report_sha256: str
    trace_sha256: str
    entities: Controls
    passed: list[str]
    directory: str
    network_sha256: str
    mqtt_sha256: str
    resilience_sha256: str
    gates_sha256: str


def expect(
    api: API,
    entity: Entity,
    predicate: Callable[[State], bool],
    description: str,
    timeout: float = 30,
) -> State:
    until = time.monotonic() + timeout
    last: State | None = None
    while time.monotonic() < until:
        try:
            last = api.state(entity.entity_id)
        except APIError as error:
            if error.status != 404:
                raise
            time.sleep(0.15)
            continue
        if predicate(last):
            return last
        time.sleep(0.15)
    raise AssertionError(f"{description}: last HA state {last!r}")


def number_equals(state: State, value: int) -> bool:
    try:
        return float(state.state) == value
    except ValueError:
        return False


def mcu_time(path: Path) -> int:
    recorded = exchanges(path)
    if not recorded:
        raise AssertionError("MCU trace is empty")
    return recorded[-1].milliseconds


def fresh_read(observer: Monitor, path: Path, siid: int, piid: int, value: str) -> None:
    baseline = len(exchanges(path))
    observer.publish("cmnd/miot-lab/miotRead", f"{siid} {piid}")
    wait_for(
        lambda: confirmed_read(exchanges(path)[baseline:], siid, piid, value),
        f"Fresh MCU readback {siid}.{piid}={value} did not arrive",
    )


def retained_discovery(port: int, controls: Controls) -> dict[str, Message]:
    retained = Monitor(port, client_id="ha-discovery-evidence")
    configs: dict[str, Message] = {}
    topics = {
        f"homeassistant/{entity.entity_id.partition('.')[0]}/{entity.unique_id}/config"
        for entity in (controls.fan, *controls.related())
    }
    profile_select = (
        f"homeassistant/select/{controls.fan.unique_id.removesuffix('_fan')}_select_pr/config"
    )

    def received() -> bool:
        nonlocal configs
        configs = {
            item.topic: item
            for item in retained.snapshot()
            if item.topic in topics and item.payload and item.retained
        }
        return len(configs) == len(topics)

    try:
        wait_for(received, "Broker did not replay retained discovery", 10)
        if any(item.topic == profile_select and item.payload for item in retained.snapshot()):
            raise AssertionError("The profile select must be withdrawn once profiles are presets")
        return configs
    finally:
        retained.close()


def verify(session: Session, api: API) -> Evidence:
    from resilience import verify_resilience

    manifest = load_manifest(session.path)
    manifest.verify(session.path)
    before = manifest.inputs_sha256
    source, binary, harness = (
        manifest.source_sha256,
        manifest.binary_sha256,
        manifest.harness_sha256,
    )
    passed: list[str] = []
    observer = Monitor(session.mqtt_port, client_id="ha-evidence")

    def record(description: str) -> None:
        passed.append(description)
        CONSOLE.print(f"[green]PASS[/green] {description}")

    try:
        controls = discover(api)
        fan, angle = controls.fan, controls.angle
        expect(api, fan, lambda state: state.state == "off", "Initial power")
        expect(api, angle, lambda state: state.state == "90", "Initial angle")
        wait_for(
            lambda: observed_network(session.path, "cloud", announcement=False),
            "MCU did not enter cloud state with the local broker",
        )
        configs = retained_discovery(session.mqtt_port, controls)
        for item in configs.values():
            payload = msgspec.json.decode(item.payload, type=Discovery)
            if not item.retained or payload.ret or payload.stat_t != "~/miot/fan/get":
                raise AssertionError(
                    "Discovery must retain configuration and confirmed state, but not commands"
                )
        expect(api, controls.timer, lambda state: number_equals(state, 0), "Initial timer")
        expect(
            api, controls.remaining, lambda state: number_equals(state, 0), "Initial remaining time"
        )
        switches = {
            entity.unique_id: entity.entity_category
            for entity in api.entities()
            if entity.entity_id.startswith("switch.") and entity.device_id == fan.device_id
        }
        if switches != {entity.unique_id: "config" for entity in controls.switches()}:
            raise AssertionError(
                f"Only the three configuration switches may join the fan, got {switches}; "
                "oscillation must remain a fan capability"
            )
        record(
            "Retained discovery groups all seven entities on one device; "
            "oscillation stays on the fan and the switches are configuration"
        )

        dashboard = msgspec.json.decode(
            api.websocket({"type": "lovelace/config", "url_path": "fan-control"}),
            type=dict[str, msgspec.Raw],
        )
        expected = msgspec.json.decode(
            msgspec.json.encode(configuration(controls)), type=dict[str, msgspec.Raw]
        )
        if {key: msgspec.json.format(value) for key, value in dashboard.items()} != {
            key: msgspec.json.format(value) for key, value in expected.items()
        }:
            raise AssertionError("Combined fan dashboard differs from its declared controls")
        record("One dashboard panel contains every fan control and remaining timer duration")

        api.service("fan", "turn_on", fan.entity_id)
        expect(api, fan, lambda state: state.state == "on", "Power on")
        expect(
            api,
            fan,
            lambda state: (
                state.attribute("preset_modes", list[str])
                == ["Direct", "Lakeside", "Campsite", "Orchard", "Terraced Field", "Sleep"]
            ),
            "Native fan presets",
        )
        trace_path = session.path / "exchanges.jsonl"
        preset_baseline = len(exchanges(trace_path))
        presets = ("Lakeside", "Sleep", "Direct", "Campsite", "Orchard", "Terraced Field", "Direct")
        for preset in presets:
            api.service("fan", "set_preset_mode", fan.entity_id, preset_mode=preset)
            expect(
                api,
                fan,
                lambda state, target=preset: state.attribute("preset_mode", str) == target,
                f"Preset {preset}",
            )
        natural_writes = [
            exchange.sent
            for exchange in exchanges(trace_path)[preset_baseline:]
            if exchange.sent.startswith("down set_properties 2 3 1")
        ]
        if natural_writes != [
            f"down set_properties 2 3 1 2 4 {profile}" for profile in (1, 2, 3, 4)
        ]:
            raise AssertionError(
                f"Each profile must share one frame with its mode: {natural_writes}"
            )
        record("HA fan presets reach the stock MCU, each profile in one frame with its mode")

        for switch in controls.switches():
            for on in (True, False):
                api.service("switch", "turn_on" if on else "turn_off", switch.entity_id)
                expect(
                    api,
                    switch,
                    lambda state, target="on" if on else "off": state.state == target,
                    f"Switch {switch.entity_id}",
                )
        record("HA configuration switches reach the stock MCU and confirm back")
        for speed in (37, 100, 1):
            api.service("fan", "set_percentage", fan.entity_id, percentage=speed)
            expect(
                api,
                fan,
                lambda state, target=speed: state.attribute("percentage", int) == target,
                f"Speed {speed}",
            )
        for oscillating in (True, False):
            api.service("fan", "oscillate", fan.entity_id, oscillating=oscillating)
            expect(
                api,
                fan,
                lambda state, target=oscillating: state.attribute("oscillating", bool) == target,
                "Oscillation",
            )
        for option in ("30", "60", "90", "120", "150"):
            api.service("select", "select_option", angle.entity_id, option=option)
            expect(api, angle, lambda state, target=option: state.state == target, "Swing angle")
        api.service("fan", "set_percentage", fan.entity_id, percentage=0)
        expect(api, fan, lambda state: state.state == "off", "Percentage zero switches power off")
        record("HA services control power, percentage, oscillation, and every angle")

        # Timer writes while off are acknowledged but ignored by the real MCU.
        timer_baseline = len(exchanges(session.path / "exchanges.jsonl"))
        api.service("number", "set_value", controls.timer.entity_id, value=1)

        def timer_ignored() -> bool:
            trace = session.path / "exchanges.jsonl"
            return confirmed_read(exchanges(trace)[timer_baseline:], 12, 2, "0", "1")

        wait_for(timer_ignored, "Timer write while off did not receive independent MCU readback")
        expect(
            api, controls.timer, lambda state: number_equals(state, 0), "Ignored timer while off"
        )
        api.service("fan", "turn_on", fan.entity_id)
        expect(api, fan, lambda state: state.state == "on", "Power on for timer")
        trace_path = session.path / "exchanges.jsonl"
        timer_commands = len(exchanges(trace_path))
        for minutes in (480, 2, 1, 0):
            api.service("number", "set_value", controls.timer.entity_id, value=minutes)
            expect(
                api,
                controls.timer,
                lambda state, target=minutes: number_equals(state, target),
                "Timer rescheduling and cancellation",
            )
            expect(
                api,
                controls.remaining,
                lambda state, target=minutes: number_equals(state, target),
                "Confirmed remaining time",
            )
        armed = [
            item.milliseconds
            for item in exchanges(trace_path)[timer_commands:]
            if item.sent == "down set_properties 12 2 1"
        ]
        if len(armed) != 1:
            raise AssertionError(
                "Expected exactly one one-minute timer command before cancellation"
            )
        # MCU virtual time may lag wall time. Cross the actual canceled deadline.
        wait_for(
            lambda: mcu_time(trace_path) >= armed[0] + 65_000,
            "MCU did not advance past the cancelled timer's deadline",
            180,
        )
        fresh_read(observer, trace_path, 2, 1, "true")
        fresh_read(observer, trace_path, 12, 2, "0")
        fresh_read(observer, trace_path, 12, 3, "0")
        expect(api, fan, lambda state: state.state == "on", "Cancelled timer leaves fan on")
        timer_commands = len(exchanges(trace_path))
        api.service("number", "set_value", controls.timer.entity_id, value=1)
        expect(api, controls.timer, lambda state: number_equals(state, 1), "Start one-minute timer")
        armed = [
            item.milliseconds
            for item in exchanges(trace_path)[timer_commands:]
            if item.sent == "down set_properties 12 2 1"
        ]
        if len(armed) != 1:
            raise AssertionError("Expected exactly one one-minute timer command before expiry")
        wait_for(
            lambda: mcu_time(trace_path) >= armed[0] + 55_000,
            "MCU did not approach the timer's deadline",
            180,
        )
        fresh_read(observer, trace_path, 2, 1, "true")
        expect(api, fan, lambda state: state.state == "off", "MCU-owned timer expiry", 180)
        fresh_read(observer, trace_path, 2, 1, "false")
        off_reads = [
            item.milliseconds
            for item in exchanges(trace_path)[timer_commands:]
            if item.received == "result 2 1 0 false" and item.sent == "ok"
        ]
        if not off_reads or not 58_000 <= min(off_reads) - armed[0] <= 70_000:
            raise AssertionError("Fan power-off readback missed its one-minute MCU deadline")
        fresh_read(observer, trace_path, 12, 2, "0")
        fresh_read(observer, trace_path, 12, 3, "0")
        expect(api, controls.timer, lambda state: number_equals(state, 0), "Expired timer")
        expect(
            api, controls.remaining, lambda state: number_equals(state, 0), "Expired remaining time"
        )
        record(
            "HA timer ignores off-state writes, reschedules, cancels, and expires through the MCU"
        )

        trace_path = session.path / "exchanges.jsonl"
        baseline = len(exchanges(trace_path))
        barrier = max((message.sequence for message in observer.snapshot()), default=0)
        observer.publish("cmnd/miot-lab/miotSet", "2 5 37")
        observer.publish("cmnd/miot-lab/miotSet", "2 6 true")

        def ignored_confirmed() -> bool:
            recorded = exchanges(trace_path)[baseline:]
            return (
                confirmed_read(recorded, 2, 5, "1", "37")
                and confirmed_read(recorded, 2, 6, "false", "true")
                and any(
                    message.sequence > barrier and message.topic == "miot-lab/miot/fan/get"
                    for message in observer.snapshot()
                )
            )

        wait_for(ignored_confirmed, "Ignored writes were not exchanged with the stock MCU", 30)
        raw = observer.latest("miot-lab/miot/fan/get")
        expected = Confirmed(
            power=False,
            speed=1,
            oscillation=False,
            angle=150,
            mode=0,
            profile=1,
            preset="Direct",
            s9=False,
            s10=False,
            s11=False,
            timer=0,
            remaining=0,
        )
        if raw is None or msgspec.json.decode(raw, type=Confirmed) != expected:
            raise AssertionError(f"Ignored MCU writes became reported state: {raw!r}")
        expect(
            api,
            fan,
            lambda state: state.state == "off" and not state.attribute("oscillating", bool),
            "Ignored writes must remain off",
        )
        record("MCU ignores speed and oscillation writes while off; HA keeps confirmed values")

        verify_resilience(session, api, observer, controls)
        record("Rapid HA speeds coalesce to the latest value with independent readback")
        record("Broker interruption during a pending write recovers confirmed state without replay")

        compose(session, "restart", "homeassistant", label="Restart Home Assistant")
        api.wait_ready()
        api.authenticate()
        if discover(api) != controls:
            raise AssertionError("Entity identities changed after HA restart")
        expect(api, angle, lambda state: state.state == "150", "Retained angle after HA restart")
        expect(api, fan, lambda state: state.state == "off", "Retained power after HA restart")
        record("HA restart restores retained state without duplicate entities")

        disconnected = time.monotonic_ns()
        compose(session, "stop", "broker", label="Stop MQTT broker")
        expect(api, fan, lambda state: state.state == "unavailable", "Broker outage availability")
        wait_for(
            lambda: observed_network(session.path, "local", disconnected),
            "Driver did not announce broker loss to the MCU",
        )
        reconnected = time.monotonic_ns()
        compose(session, "start", "broker", label="Restart MQTT broker")
        wait_for(
            lambda: observed_network(session.path, "cloud", reconnected),
            "Driver did not announce broker recovery to the MCU",
            60,
        )
        expect(api, fan, lambda state: state.state == "off", "Broker reconnect state", 60)
        if discover(api) != controls:
            raise AssertionError("Entity identities changed after broker restart")
        record("Broker loss/recovery updates MCU network state and restores HA availability")

        api.service("fan", "turn_on", fan.entity_id, percentage=37)
        expect(
            api,
            fan,
            lambda state: state.state == "on" and state.attribute("percentage", int) == 37,
            "Power and percentage order",
        )
        (session.path / "kill-host").touch()
        wait_for((session.path / "host-stopped").exists, "Host was not killed")
        expect(api, fan, lambda state: state.state == "unavailable", "Actual firmware last will")
        baseline = len(exchanges(trace_path))
        barrier = max((message.sequence for message in observer.snapshot()), default=0)
        (session.path / "restart-host").touch()
        wait_for((session.path / "host-restarted").exists, "Host did not restart")

        def refreshed() -> bool:
            recorded = exchanges(trace_path)[baseline:]
            return (
                confirmed_read(recorded, 2, 1, "true")
                and confirmed_read(recorded, 2, 5, "37")
                and any(
                    message.sequence > barrier
                    and message.topic == "miot-lab/miot/fan/get"
                    and msgspec.json.decode(message.payload, type=Confirmed).power
                    and msgspec.json.decode(message.payload, type=Confirmed).speed == 37
                    for message in observer.snapshot()
                )
            )

        wait_for(refreshed, "Restarted driver did not read and publish surviving MCU state", 60)
        expect(
            api,
            fan,
            lambda state: state.state == "on" and state.attribute("percentage", int) == 37,
            "Surviving MCU state after host restart",
            60,
        )
        if discover(api) != controls:
            raise AssertionError("Entity identities changed after firmware restart")
        record("Killed firmware publishes actual LWT; restarted driver reads the surviving MCU")

        fresh = Monitor(session.mqtt_port, client_id="ha-retained-evidence")
        try:
            time.sleep(0.5)
            if any(item.topic.startswith("cmnd/") and item.retained for item in fresh.snapshot()):
                raise AssertionError("HA retained a command")
        finally:
            fresh.close()
        stop_bridge(session)
        report = session.path / "results/robot_output.xml"
        checked_report(report.read_bytes())
        if not (session.path / "bridge-finished").is_file():
            raise AssertionError("Bridge runner did not exit successfully")
        if source != source_digest() or binary != digest(BINARY) or harness != peer_tools_digest():
            raise AssertionError("Inputs changed during the lab check")
        manifest.verify(session.path)
        write_json(session.path / "mqtt-messages.json", observer.snapshot())
        record("No retained commands; unchanged inputs and clean stock-MCU teardown")
        return Evidence(
            source,
            binary,
            harness,
            before,
            digest(report),
            digest(trace_path),
            controls,
            passed,
            str(session.path.relative_to(ROOT)),
            digest(session.path / "network-events.jsonl"),
            digest(session.path / "mqtt-messages.json"),
            digest(session.path / "resilience.json"),
            digest(session.path / "write-gate-events.jsonl"),
        )
    finally:
        observer.close()
