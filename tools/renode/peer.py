"""Robot library connecting the native OpenBeken host application to the MCU UART."""

import math
import os
import selectors
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Annotated, BinaryIO

import msgspec


class Configuration(msgspec.Struct, forbid_unknown_fields=True):
    credentials: Annotated[list[bool], msgspec.Meta(min_length=4, max_length=4)]
    reboots: Annotated[int, msgspec.Meta(ge=0)]
    access_points: Annotated[int, msgspec.Meta(ge=0)]
    settings: str
    startup: str | None


class Peer:
    ROBOT_LIBRARY_SCOPE: str = "TEST"

    def __init__(self, output: str | None = None) -> None:
        """`output` is the directory every peer's state must stay beneath; no peer starts without it."""
        self.output: Path | None = None if output is None else Path(output)
        self.process: subprocess.Popen[bytes] | None = None
        self.log: BinaryIO | None = None
        self.buffer: bytes = b""
        self.channels: tuple[int, ...] = ()
        self.result: int = 0
        self.transmitted: list[str] = []
        self.work: tempfile.TemporaryDirectory[str] | None = None
        self.clock_milliseconds: int = 0
        self.configuration: Configuration | None = None
        self.binary: str = ""
        self.directory: str = ""

    def output_root(self) -> Path:
        if self.output is None:
            raise ValueError(
                "Host peers need an output directory; pass it when importing the library"
            )
        return self.output

    def start_peer(self, binary: str, directory: str, flash: bytes | None = None) -> None:
        """Start an isolated peer, with all flash/config state in its results directory."""
        work = Path(directory).resolve()
        root = self.output_root().resolve()
        if not work.is_relative_to(root) or work == root:
            raise ValueError("Host peer outputs must stay beneath the driver state directory")
        self.close_peer()
        work.mkdir(parents=True, exist_ok=True)
        self.log = (work / "host.log").open("ab" if flash is not None else "wb")
        if flash is not None:
            self.log.write(b"\n> RESTART FROM SAVED FLASH\n")
        self.work = tempfile.TemporaryDirectory(prefix="host-", dir=work)
        command = [binary]
        if flash is not None:
            if len(flash) != 2 * 1024 * 1024:
                raise ValueError("Host flash snapshot must contain the complete simulator flash")
            snapshot = Path(self.work.name) / "flash.bin"
            snapshot.write_bytes(flash)
            command.append(str(snapshot))
        self.process = subprocess.Popen(
            command,
            cwd=self.work.name,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        self.buffer = b""
        self.transmitted = []
        self.clock_milliseconds = 0
        self.configuration = None
        self.binary = binary
        self.directory = directory
        if self._reply():
            raise AssertionError("Host sent UART data before its driver was started")

    def close_peer(self, expected_returncode: int = 0) -> None:
        process = self.process
        self.process = None
        returncode = 0
        if process is not None:
            try:
                remaining, _ = process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                remaining, _ = process.communicate()
            returncode = process.returncode
            if self.log is not None:
                self.log.write(remaining)
        if self.log is not None:
            self.log.close()
            self.log = None
        if self.work is not None:
            self.work.cleanup()
            self.work = None
        if process is not None and returncode != expected_returncode:
            raise RuntimeError(f"OpenBeken host exited with status {returncode}")

    def _reply(self) -> str:
        process = self.process
        assert process is not None and process.stdout is not None
        deadline = time.monotonic() + 10
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while True:
                while b"\n" in self.buffer:
                    raw, self.buffer = self.buffer.split(b"\n", 1)
                    if self.log is not None:
                        self.log.write(raw + b"\n")
                        self.log.flush()
                    if raw.startswith(b"MIOT_STATE\t"):
                        self.configuration = msgspec.json.decode(
                            raw.removeprefix(b"MIOT_STATE\t"), type=Configuration
                        )
                        continue
                    if not raw.startswith(b"MIOT_REPLY\t"):
                        continue
                    parts = raw.decode("ascii").split("\t")
                    if len(parts) != 4:
                        raise ValueError("Malformed host reply")
                    self.result = int(parts[1])
                    data = bytes.fromhex(parts[2]).decode("ascii")
                    self.channels = tuple(int(value) for value in parts[3].split(","))
                    if len(self.channels) != 64:
                        raise ValueError("Host reply must contain all 64 channels")
                    return data
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise TimeoutError("OpenBeken host did not reply; see host.log")
                chunk = os.read(process.stdout.fileno(), 65536)
                if not chunk:
                    raise RuntimeError(f"OpenBeken host exited: {process.poll()}; see host.log")
                self.buffer += chunk
                if len(self.buffer) > 1024 * 1024:
                    raise ValueError("Unbounded host output")

    def request(self, text: str) -> str:
        """Exchange one bounded harness request and return exactly its UART output."""
        process = self.process
        assert process is not None and process.stdin is not None
        if "\n" in text or "\r" in text or len(text) >= 8190:
            raise ValueError("Invalid host harness request")
        if self.log is not None:
            self.log.write(f"> {text}\n".encode("ascii"))
        process.stdin.write((text + "\n").encode("ascii"))
        process.stdin.flush()
        return self._reply()

    def peer_command(self, command: str, expected: int = 0) -> None:
        data = self.request("command " + command)
        if self.result != expected or data:
            raise AssertionError(f"Command {command!r}: result={self.result}, UART={data!r}")

    def peer_channel(self, channel: int, value: int) -> None:
        if self.request(f"channel {channel} {value}") or self.result:
            raise AssertionError("Channel update failed or sent unsolicited UART data")

    def peer_at_time(self, milliseconds: float) -> None:
        """Advance callbacks from Renode TerminalTester timestamps, in milliseconds."""
        if not math.isfinite(milliseconds) or milliseconds < 0:
            raise ValueError("Invalid MCU virtual time")
        timestamp = int(milliseconds)
        elapsed = timestamp - self.clock_milliseconds
        if not 0 <= elapsed <= 0xFFFFFFFF:
            raise ValueError("MCU virtual time moved backwards or jumped too far")
        if self.request(f"advance {elapsed}") or self.result:
            raise AssertionError("Host clock advancement failed or emitted unsolicited UART data")
        self.clock_milliseconds = timestamp

    def peer_clock_at_least(self, seconds: float) -> bool:
        return self.clock_milliseconds >= int(seconds * 1000)

    def peer_should_report(self, channel: int, value: int) -> None:
        if not 0 <= channel < len(self.channels) or self.channels[channel] != value:
            raise AssertionError(f"Channel {channel}: expected {value}, got {self.channels}")

    def peer_receive(self, text: str) -> str:
        data = self.request("uart " + (text + "\r").encode("ascii").hex())
        if self.result or not data.endswith("\r") or data.count("\r") != 1:
            raise AssertionError(f"Expected exactly one driver reply to {text!r}, got {data!r}")
        reply = data[:-1]
        self.transmitted.append(reply)
        return reply

    def peer_should_have_sent(self, reply: str) -> None:
        if reply not in self.transmitted:
            raise AssertionError(f"Driver never sent {reply!r}: {self.transmitted}")

    def peer_configuration(self) -> Configuration:
        self.configuration = None
        if self.request("configuration") or self.result or self.configuration is None:
            raise AssertionError("Host did not return configuration without unsolicited UART data")
        return self.configuration

    def peer_seed_configuration(self) -> Configuration:
        if self.request("seed-configuration") or self.result:
            raise AssertionError("Failed to save fixture configuration and startup script")
        state = self.peer_configuration()
        if state.credentials != [True] * 4 or state.startup is None:
            raise AssertionError("Both fixture networks and the startup script must exist")
        return state

    def peer_main_second(self) -> None:
        if self.request("main-second") or self.result:
            raise AssertionError("Main callback failed or emitted unsolicited UART data")

    def peer_restart(self) -> None:
        if self.request("snapshot") or self.result:
            raise AssertionError("Flash snapshot failed or emitted unsolicited UART data")
        assert self.work is not None
        flash = (Path(self.work.name) / "flash.bin").read_bytes()
        timestamp = self.clock_milliseconds
        self.start_peer(self.binary, self.directory, flash)
        self.clock_milliseconds = timestamp
