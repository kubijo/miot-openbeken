"""Real MQTT transport checks for the compiled OpenBeken host application."""

import fcntl
import hashlib
import signal
import socket
import subprocess
import sys
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from threading import Event, Lock
from typing import BinaryIO

import msgspec
import paho.mqtt.client as mqtt
import tyro
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import CONSOLE, ROOT, show_path, write_json
from openbeken.manage import PeerBuild, peer_tools_digest, source_digest
from renode.peer import Peer

STATE = Path(__file__).resolve().parent / ".state/mqtt"
BINARY = STATE.parent / "host-normal/miot-peer"


class Evidence(msgspec.Struct):
    build: PeerBuild
    fixtures_sha256: dict[str, str]
    host_log_sha256: str
    broker_log_sha256: str
    passed: list[str]


def validated_build() -> PeerBuild:
    receipt = msgspec.json.decode(BINARY.with_name("peer-build.json").read_bytes(), type=PeerBuild)
    if (
        receipt.source_sha256 != source_digest()
        or receipt.harness_sha256 != peer_tools_digest()
        or receipt.binary_sha256 != hashlib.sha256(BINARY.read_bytes()).hexdigest()
    ):
        raise ValueError("Rebuild the MQTT peer; source, harness or executable receipt differs")
    return receipt


def fixture_hashes() -> dict[str, str]:
    paths = [
        Path(__file__),
        ROOT / "tools/renode/peer.py",
        ROOT / "tools/common.py",
        ROOT / "pyproject.toml",
        ROOT / "uv.lock",
    ]
    return {
        str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths
    }


def check() -> None:
    """Verify real MQTT transport using the current compiled firmware peer."""
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "run.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        evidence = STATE / "evidence.json"
        evidence.unlink(missing_ok=True)
        before, fixtures = validated_build(), fixture_hashes()
        snapshot = STATE / "miot-peer"
        temporary = snapshot.with_suffix(".tmp")
        temporary.write_bytes(BINARY.read_bytes())
        temporary.chmod(0o555)
        temporary.replace(snapshot)
        if hashlib.sha256(snapshot.read_bytes()).hexdigest() != before.binary_sha256:
            raise ValueError("Executable changed while copying MQTT test input")
        _check(snapshot)
        if validated_build() != before or fixture_hashes() != fixtures:
            raise ValueError("MQTT test inputs changed during the check")
        write_json(
            evidence,
            Evidence(
                before,
                fixtures,
                hashlib.sha256((STATE / "peer/host.log").read_bytes()).hexdigest(),
                hashlib.sha256((STATE / "broker.log").read_bytes()).hexdigest(),
                ["connect", "command", "restart", "last-will"],
            ),
        )
        show_path("Evidence", evidence)


class Message(msgspec.Struct):
    topic: str
    payload: bytes
    retained: bool
    sequence: int = 0
    monotonic_ns: int = 0


class Monitor:
    def __init__(self, port: int, *, client_id: str = "lab-observer") -> None:
        self.messages: deque[Message] = deque(maxlen=10000)
        self.lock: Lock = Lock()
        self.ready: Event = Event()
        self.received: int = 0
        self.client: mqtt.Client = mqtt.Client(CallbackAPIVersion.VERSION2, client_id)
        self.client.on_connect = self._connected
        self.client.on_subscribe = self._subscribed
        self.client.on_message = self._message
        self.client.connect("127.0.0.1", port)
        self.client.loop_start()
        if not self.ready.wait(10):
            self.close()
            raise TimeoutError("MQTT observer did not subscribe")

    def _connected(
        self,
        client: mqtt.Client,
        _userdata: object,
        _flags: mqtt.ConnectFlags,
        reason: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        if not reason.is_failure:
            client.subscribe("#", qos=1)

    def _subscribed(
        self,
        _client: mqtt.Client,
        _userdata: object,
        _mid: int,
        reasons: list[ReasonCode],
        _properties: Properties | None,
    ) -> None:
        if reasons and not any(reason.is_failure for reason in reasons):
            self.ready.set()

    def _message(self, _client: mqtt.Client, _userdata: object, message: mqtt.MQTTMessage) -> None:
        observed = time.monotonic_ns()
        with self.lock:
            self.received += 1
            self.messages.append(
                Message(
                    message.topic, bytes(message.payload), message.retain, self.received, observed
                )
            )

    def publish(self, topic: str, payload: str, *, retain: bool = False) -> None:
        result = self.client.publish(topic, payload, qos=1, retain=retain)
        result.wait_for_publish(10)
        if not result.is_published():
            raise TimeoutError("MQTT publication was not acknowledged")

    def latest(self, topic: str) -> bytes | None:
        with self.lock:
            return next(
                (item.payload for item in reversed(self.messages) if item.topic == topic), None
            )

    def snapshot(self) -> list[Message]:
        with self.lock:
            return list(self.messages)

    def close(self) -> None:
        self.client.disconnect()
        self.client.loop_stop()


class NetworkPeer(Peer):
    def output_root(self) -> Path:
        return STATE


class Broker:
    def __init__(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self.directory: Path = directory
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            self.port: int = listener.getsockname()[1]
        self.process: subprocess.Popen[bytes] | None = None
        self.log: BinaryIO = (directory / "broker.log").open("wb")
        (directory / "mosquitto.conf").write_text(
            f"listener {self.port} 127.0.0.1\nallow_anonymous true\npersistence false\n"
        )

    def start(self) -> None:
        self.process = subprocess.Popen(
            ["mosquitto", "-c", str(self.directory / "mosquitto.conf"), "-v"],
            cwd=self.directory,
            stdout=self.log,
            stderr=subprocess.STDOUT,
        )
        until = time.monotonic() + 10
        while time.monotonic() < until:
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.2):
                    return
            except OSError as error:
                if self.process.poll() is not None:
                    raise RuntimeError("Broker exited; see broker.log") from error
                time.sleep(0.05)
        raise TimeoutError("Broker did not start")

    def stop(self) -> None:
        if self.process is not None:
            self.process.terminate()
            self.process.wait(timeout=10)
            self.process = None

    def close(self) -> None:
        self.stop()
        self.log.close()


def pump(peer: Peer, predicate: Callable[[], bool], timeout: float = 20) -> None:
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        if predicate():
            return
        peer.request("advance 10")
        time.sleep(0.01)
    raise TimeoutError("Firmware did not reach the expected MQTT state; see host.log")


def _check(binary: Path) -> None:
    """Verify real connection, commands, broker restart, refusal, and last will."""
    STATE.mkdir(parents=True, exist_ok=True)
    broker = Broker(STATE)
    peer = NetworkPeer()
    observer: Monitor | None = None
    expected_exit = 0
    CONSOLE.print("[bold]OpenBeken Linux MQTT transport[/bold]")
    try:
        broker.start()
        observer = Monitor(broker.port)
        peer.start_peer(str(binary), str(STATE / "peer"))
        peer.peer_command("SetChannelType 5 Toggle")
        peer.request(f"network {broker.port}")
        connected = observer
        pump(peer, lambda: connected.latest("miot-lab/connected") == b"online")
        CONSOLE.print("[green]PASS[/green] Connect and publish availability")
        observer.publish("miot-lab/5/set", "1")
        pump(peer, lambda: len(peer.channels) > 5 and peer.channels[5] == 1)
        CONSOLE.print("[green]PASS[/green] Broker command reaches firmware channel")
        broker.stop()
        # Observe EOF, attempt connection while the broker is absent, then recover.
        for _ in range(1200):
            peer.request("advance 10")
        broker.start()
        observer.close()
        observer = Monitor(broker.port)
        reconnected = observer
        pump(
            peer,
            lambda: reconnected.latest("miot-lab/connected") == b"online",
        )
        observer.publish("miot-lab/5/set", "0")
        pump(peer, lambda: peer.channels[5] == 0)
        CONSOLE.print("[green]PASS[/green] EOF, refused connection, and broker restart")
        assert peer.process is not None
        peer.process.kill()
        expected_exit = -signal.SIGKILL
        if peer.process.wait(timeout=5) != expected_exit:
            raise AssertionError("Host did not exit with the requested signal")
        until = time.monotonic() + 10
        while observer.latest("miot-lab/connected") != b"offline":
            if time.monotonic() >= until:
                raise TimeoutError("Broker did not publish the firmware last will")
            time.sleep(0.02)
        CONSOLE.print("[green]PASS[/green] Broker publishes actual firmware last will")
    finally:
        try:
            peer.close_peer(expected_exit)
        finally:
            if observer is not None:
                observer.close()
            broker.close()


if __name__ == "__main__":
    tyro.cli(check)
