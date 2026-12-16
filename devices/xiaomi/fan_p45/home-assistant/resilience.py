"""Exercise queued HA writes and broker loss before a selected MCU write is delivered."""

import time
import uuid
from pathlib import Path
from typing import Literal

import msgspec
from api import API, State
from checks import exchanges, observed_network
from common import write_json
from dashboard import Controls
from gate import GateEvent, GateRelease, GateRequest
from manage import Session, compose, wait_for
from openbeken.network import Message, Monitor
from ordering import (
    assert_speed_burst,
    assert_speed_order,
    automatic_speed_readback,
    speed_confirmations,
)
from verify import Confirmed, expect, fresh_read, mcu_time

from devices.xiaomi.fan_p45.renode.properties import PropertyId


class BurstEvidence(msgspec.Struct):
    initial: int
    requested: list[int]
    sent: list[int]
    issued_ns: list[int]
    first_confirmation_ns: int
    final_confirmation_ns: int
    finished_ns: int
    final_state: State


class OutageEvidence(msgspec.Struct):
    started_ns: int
    held: GateEvent
    released: GateEvent
    broker_stopped_ns: int
    broker_restarting_ns: int
    held_state: State
    recovered_state: State
    final_state: State
    observed_until_milliseconds: int
    finished_ns: int


class Evidence(msgspec.Struct):
    burst: BurstEvidence
    outage: OutageEvidence


def messages_since(observer: Monitor, started: int) -> list[Message]:
    return [message for message in observer.snapshot() if message.monotonic_ns >= started]


def gate_event(
    directory: Path, request: GateRequest, phase: Literal["held", "released"]
) -> GateEvent:
    path = directory / f"write-gate-{phase}.json"

    def ready() -> bool:
        return (
            path.exists()
            and msgspec.json.decode(path.read_bytes(), type=GateEvent).id == request.id
        )

    wait_for(ready, f"UART write gate never reached {phase}", 10)
    event = msgspec.json.decode(path.read_bytes(), type=GateEvent)
    if event.command != request.command or event.phase != phase:
        raise AssertionError("UART gate receipt does not match its request")
    return event


def verify_resilience(session: Session, api: API, observer: Monitor, controls: Controls) -> None:
    trace = session.path / "exchanges.jsonl"
    fan = controls.fan

    def state_at(speed: int) -> State:
        return expect(
            api,
            fan,
            lambda state: state.state == "on" and state.attribute("percentage", int) == speed,
            f"HA confirmed speed {speed}",
        )

    def published(speed: int, after: int) -> bool:
        return any(
            message.topic == "miot-lab/miot/fan/get"
            and not message.retained
            and msgspec.json.decode(message.payload, type=Confirmed).speed == speed
            for message in messages_since(observer, after)
        )

    api.service("fan", "turn_on", fan.entity_id, percentage=23)
    state_at(23)
    fresh_read(observer, trace, 2, 1, "true")
    fresh_read(observer, trace, 2, 5, "23")
    baseline = len(exchanges(trace))
    speeds = [13, 88, 21, 67, 42, 73]
    issued: list[int] = []
    for speed in speeds:
        issued.append(time.monotonic_ns())
        api.service("fan", "set_percentage", fan.entity_id, percentage=speed)
    wait_for(
        lambda: automatic_speed_readback(exchanges(trace)[baseline:], speeds[-1]),
        "Burst lacked automatic post-write readback",
    )
    burst_state = state_at(speeds[-1])
    wait_for(lambda: published(speeds[-1], issued[0]), "Burst did not publish its final state")
    recorded = exchanges(trace)[baseline:]
    changes = [item for item in speed_confirmations(recorded) if item.speed != 23]
    if not changes or issued[-1] >= changes[0].monotonic_ns:
        raise AssertionError("HA burst did not finish before the first MCU confirmation")
    sent = assert_speed_burst(recorded, messages_since(observer, issued[0]), 23, speeds)
    burst = BurstEvidence(
        23,
        speeds,
        sent,
        issued,
        changes[0].monotonic_ns,
        next(item.monotonic_ns for item in changes if item.speed == speeds[-1]),
        time.monotonic_ns(),
        burst_state,
    )
    # Keep explicit verification reads outside the automatic-readback evidence window.
    fresh_read(observer, trace, 2, 5, str(speeds[-1]))

    # Stop the real broker while the driver is waiting to deliver this exact write.
    baseline = len(exchanges(trace))
    started = time.monotonic_ns()
    request = GateRequest(uuid.uuid4().hex, PropertyId(service=2, property=5), "66")
    write_json(session.path / "write-gate.json", request)
    try:
        api.service("fan", "set_percentage", fan.entity_id, percentage=66)
        held = gate_event(session.path, request, "held")
        held_state = api.state(fan.entity_id)
        if held_state.state != "on" or held_state.attribute("percentage", int) != 73:
            raise AssertionError("HA changed speed before the held write reached the MCU")
        if any(
            message.topic == "miot-lab/miot/fan/get"
            and not message.retained
            and msgspec.json.decode(message.payload, type=Confirmed).speed != 73
            for message in messages_since(observer, started)
        ):
            raise AssertionError("MQTT changed speed before the held write reached the MCU")
        compose(session, "stop", "broker", label="Interrupt broker during pending UART write")
        stopped = time.monotonic_ns()
        expect(api, fan, lambda state: state.state == "unavailable", "Pending-write outage", 10)
    finally:
        write_json(session.path / "write-gate-release.json", GateRelease(request.id))
    released = gate_event(session.path, request, "released")
    if (
        not held.monotonic_ns < stopped < released.monotonic_ns
        or held.milliseconds != released.milliseconds
    ):
        raise AssertionError("Broker outage did not occur while the UART write was held")
    wait_for(
        lambda: observed_network(session.path, "local", stopped),
        "MCU did not enter local state during the pending-write outage",
    )
    # The driver's independent post-write read must complete while MQTT is down.
    wait_for(
        lambda: automatic_speed_readback(exchanges(trace)[baseline:], 66),
        "Pending write was not confirmed while the broker was down",
    )
    if any(
        item.speed == 66 and item.monotonic_ns <= released.monotonic_ns
        for item in speed_confirmations(exchanges(trace)[baseline:])
    ):
        raise AssertionError("Held speed reached the MCU before the gate was released")
    restarting = time.monotonic_ns()
    compose(session, "start", "broker", label="Recover broker after confirmed MCU write")
    wait_for(
        lambda: observed_network(session.path, "cloud", restarting),
        "MCU did not return to cloud state after the pending-write outage",
        60,
    )
    recovered_state = state_at(66)
    wait_for(lambda: published(66, restarting), "Recovery did not publish confirmed speed 66")
    fresh_read(observer, trace, 2, 5, "66")

    # A new value makes delayed replay observable instead of idempotently writing 66 again.
    api.service("fan", "set_percentage", fan.entity_id, percentage=19)
    wait_for(
        lambda: automatic_speed_readback(exchanges(trace)[baseline:], 19),
        "Recovery speed lacked automatic post-write readback",
    )
    state_at(19)
    wait_for(lambda: published(19, started), "Recovery did not publish confirmed speed 19")
    assert_speed_order(exchanges(trace)[baseline:], messages_since(observer, started), 73, [66, 19])
    fresh_read(observer, trace, 2, 5, "19")
    # Cross a background-refresh interval as well as draining the write queue.
    until = mcu_time(trace) + 12_000
    wait_for(
        lambda: mcu_time(trace) >= until, "MCU did not cross the reconnect observation window", 30
    )
    fresh_read(observer, trace, 2, 5, "19")
    final_state = state_at(19)
    assert_speed_order(exchanges(trace)[baseline:], messages_since(observer, started), 73, [66, 19])
    write_json(
        session.path / "resilience.json",
        Evidence(
            burst,
            OutageEvidence(
                started,
                held,
                released,
                stopped,
                restarting,
                held_state,
                recovered_state,
                final_state,
                mcu_time(trace),
                time.monotonic_ns(),
            ),
        ),
    )
    api.service("fan", "turn_off", fan.entity_id)
    expect(api, fan, lambda state: state.state == "off", "Restore power after resilience checks")
    fresh_read(observer, trace, 2, 1, "false")
