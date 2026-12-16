"""Wall-clock-paced bridge between real host MQTT and the unchanged fan MCU."""

import os
import signal
import time
from pathlib import Path
from typing import Literal

import msgspec
from common import write_json
from gate import hold_write
from renode.peer import Peer
from renode.trace import Exchange

from devices.xiaomi.fan_p45.device import PRESET
from devices.xiaomi.fan_p45.renode.stimulus import (
    NETWORK_STATES,
    ButtonRelease,
    ButtonRequest,
    NetworkObservation,
    NetworkState,
)

HERE = Path(__file__).resolve().parent


class Bridge(Peer):
    def __init__(self, session: str) -> None:
        super().__init__()
        self.session: Path = Path(session).resolve()
        self.state_root: Path = (
            Path(os.environ["XIAOMI_FANS_ROOT"]) / "devices/xiaomi/fan_p45/home-assistant/.state"
        ).resolve()
        root = self.state_root
        if not self.session.is_relative_to(root) or self.session == root:
            raise ValueError("Bridge session must stay below the lab state directory")
        self.started: float = 0
        self.port: int = 0
        self.network_pending: NetworkState | None = None
        self.network_announced_ns: int = 0
        self.network_source: Literal["announcement", "query"] = "announcement"
        self.button: ButtonRequest | None = None
        self.button_pressed: int = 0

    def output_root(self) -> Path:
        return self.state_root

    def start_lab_peer(self, binary: str, port: int) -> None:
        self.port = port
        self.start_peer(binary, str(self.session / "peer"))
        self.request(f"network {port}")
        for raw in PRESET.read_text().splitlines():
            line = raw.strip()
            if line and not line.startswith("//"):
                self.peer_command(line)
        self.started = time.monotonic()

    def peer_at_time(self, milliseconds: float) -> None:
        delay = self.started + milliseconds / 1000 - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        super().peer_at_time(milliseconds)
        write_json(self.session / "bridge-state.json", {"channels": self.channels})

    def peer_receive(self, text: str) -> str:
        observed = time.monotonic_ns()
        reply = super().peer_receive(text)
        # The MCU is paused at its UART poll. Preserve pacing after the test gate.
        self.started += hold_write(self.session, reply, self.clock_milliseconds)
        with (self.session / "exchanges.jsonl").open("ab") as trace:
            trace.write(
                msgspec.json.encode(Exchange(self.clock_milliseconds, text, reply, observed))
                + b"\n"
            )
        if reply.startswith("down MIIO_net_change "):
            self.network_pending = msgspec.convert(reply.split()[-1], type=NetworkState)
            self.network_announced_ns = observed
            self.network_source = "announcement"
        elif text == "net":
            self.network_pending = msgspec.convert(reply, type=NetworkState)
            self.network_announced_ns = observed
            self.network_source = "query"
        return reply

    def lab_network_pending(self) -> bool:
        return self.network_pending is not None

    def lab_observe_network(self, value: int) -> None:
        state = self.network_pending
        if state is None or value != NETWORK_STATES[state]:
            raise AssertionError(f"MCU did not apply network announcement {state}: {value}")
        observation = NetworkObservation(
            state,
            self.network_announced_ns,
            time.monotonic_ns(),
            self.clock_milliseconds,
            self.network_source,
        )
        with (self.session / "network-events.jsonl").open("ab") as trace:
            trace.write(msgspec.json.encode(observation) + b"\n")
        self.network_pending = None

    def lab_button_action(self) -> Literal["press", "release", "none"]:
        if self.button is not None:
            return "release" if self.clock_milliseconds - self.button_pressed >= 400 else "none"
        request = self.session / "button-request.json"
        if not request.exists():
            return "none"
        self.button = msgspec.json.decode(request.read_bytes(), type=ButtonRequest)
        return "press"

    def lab_button_applied(self, action: Literal["press", "release"]) -> None:
        assert self.button is not None
        if action == "press":
            self.button_pressed = self.clock_milliseconds
            return
        write_json(
            self.session / "button-release.json",
            ButtonRelease(
                self.button.id, self.button_pressed, self.clock_milliseconds, time.monotonic_ns()
            ),
        )
        (self.session / "button-request.json").unlink()
        self.button = None

    def lab_should_stop(self) -> bool:
        if self.clock_milliseconds >= 2000 and not (self.session / "ready").exists():
            (self.session / "ready").touch()
        if (self.session / "kill-host").exists():
            (self.session / "kill-host").unlink()
            assert self.process is not None
            self.process.kill()
            self.close_peer(-signal.SIGKILL)
            (self.session / "peer/host.log").rename(self.session / "peer/host-before-restart.log")
            (self.session / "host-stopped").touch()
            until = time.monotonic() + 120
            while not (self.session / "restart-host").exists():
                if (self.session / "stop").exists():
                    return True
                if time.monotonic() >= until:
                    raise TimeoutError("No request to restart the host")
                time.sleep(0.05)
            (self.session / "restart-host").unlink()
            timestamp = self.clock_milliseconds
            self.start_lab_peer(self.binary, self.port)
            self.clock_milliseconds = timestamp
            self.started = time.monotonic() - timestamp / 1000
            (self.session / "host-restarted").touch()
        return (self.session / "stop").exists()
