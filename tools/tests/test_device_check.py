"""Classify module HTTP replies the way the flashed-module burst relies on."""

import socket
import socketserver
import threading
from collections.abc import Generator

import pytest

from tools.openbeken.device_check import EXPECTED, Outcome, fetch

REPLIES = {
    "whole": b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n" + EXPECTED,
    "short": b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n" + EXPECTED[:5],
    "silent": b"",
}


class Module(socketserver.ThreadingTCPServer):
    daemon_threads = True
    reply = "whole"


class Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        assert isinstance(self.server, Module)
        connection: socket.socket = self.request
        _ = connection.recv(4096)
        connection.sendall(REPLIES[self.server.reply])


@pytest.fixture
def module() -> Generator[Module]:
    with Module(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield server
        server.shutdown()


def address(sockname: tuple[str, int]) -> str:
    return f"{sockname[0]}:{sockname[1]}"


@pytest.mark.parametrize(
    ("reply", "outcome"),
    [("whole", "whole"), ("short", "incomplete"), ("silent", "incomplete")],
)
def test_reply_outcome(module: Module, reply: str, outcome: Outcome) -> None:
    module.reply = reply
    sample = fetch(address(module.socket.getsockname()), 0, 0.0, 2.0, parallel=False)
    assert sample.outcome == outcome, sample.error


def test_closed_port_is_refused() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        free = address(probe.getsockname())
    assert fetch(free, 0, 0.0, 2.0, parallel=False).outcome == "refused"
