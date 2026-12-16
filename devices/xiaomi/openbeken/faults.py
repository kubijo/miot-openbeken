"""Generated UART faults and a contract oracle for the real native MIoT driver."""

import random
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Literal

import msgspec
from renode.peer import Peer

type Property = Literal[1, 5, 6, 7, 2]
type Delivery = Literal["reply", "drop", "error", "wrong-id", "duplicate", "late"]
type Damage = Literal["atomic", "overflow", "binary", "long", "empty", "unknown", "timeout"]
type Cut = Annotated[int, msgspec.Meta(ge=0, le=1024)]


class Mapping(msgspec.Struct, frozen=True):
    property: Property
    channel: int
    boolean: bool
    minimum: int
    maximum: int
    step: int = 1
    writable: bool = True

    def wire(self, value: int) -> str:
        return ("true" if value else "false") if self.boolean else str(value)

    def accepts(self, value: int) -> bool:
        return self.minimum <= value <= self.maximum


# Deliberately small test configuration: boolean, integer, stepped and read-only.
MAPPINGS: dict[Property, Mapping] = {
    item.property: item
    for item in (
        Mapping(1, 1, boolean=True, minimum=0, maximum=1),
        Mapping(5, 2, boolean=False, minimum=1, maximum=100),
        Mapping(6, 3, boolean=True, minimum=0, maximum=1),
        Mapping(7, 4, boolean=False, minimum=30, maximum=150, step=30),
        Mapping(2, 5, boolean=False, minimum=0, maximum=255, writable=False),
    )
}


class Write(msgspec.Struct, tag=True, forbid_unknown_fields=True):
    property: Property
    value: Annotated[int, msgspec.Meta(ge=-2147483648, le=2147483647)]


class Poll(msgspec.Struct, tag=True, forbid_unknown_fields=True):
    delivery: Delivery = "reply"
    apply: bool = True
    cut: Cut = 0


class Notify(msgspec.Struct, tag=True, forbid_unknown_fields=True):
    property: Property
    value: int
    cut: Cut = 0


class Noise(msgspec.Struct, tag=True, forbid_unknown_fields=True):
    damage: Damage
    cut: Cut = 0


class Wait(msgspec.Struct, tag=True, forbid_unknown_fields=True):
    milliseconds: Annotated[int, msgspec.Meta(ge=0, le=5000)]


class Restart(msgspec.Struct, tag=True, forbid_unknown_fields=True):
    pass


type Action = Write | Poll | Notify | Noise | Wait | Restart


class Scenario(msgspec.Struct, forbid_unknown_fields=True):
    seed: Annotated[int, msgspec.Meta(ge=0, le=2**32 - 1)]
    actions: Annotated[list[Action], msgspec.Meta(max_length=2000)]
    version: Literal[1] = 1


class Failure(msgspec.Struct):
    check: str
    action: int
    detail: str


class ViolationError(AssertionError):
    def __init__(self, check: str, detail: str) -> None:
        super().__init__(detail)
        self.check = check


def require(condition: bool, check: str, detail: str) -> None:  # noqa: FBT001 - an assert-style guard
    if not condition:
        raise ViolationError(check, detail)


def decode_scenario(data: bytes) -> Scenario:
    scenario = msgspec.json.decode(data, type=Scenario)
    for action in scenario.actions:
        if isinstance(action, Notify) and not MAPPINGS[action.property].accepts(action.value):
            raise ValueError("Notification outside the configured range")
    return scenario


def generate(seed: int, steps: int) -> Scenario:
    if not 0 <= seed < 2**32 or not 1 <= steps <= 2000:
        raise ValueError("Seed or campaign length outside supported bounds")
    rng = random.Random(seed)
    actions: list[Action] = []
    deliveries: tuple[Delivery, ...] = ("reply", "drop", "error", "wrong-id", "duplicate", "late")
    damage: tuple[Damage, ...] = (
        "atomic",
        "overflow",
        "binary",
        "long",
        "empty",
        "unknown",
        "timeout",
    )
    while len(actions) < steps:
        mapping = rng.choice(tuple(MAPPINGS.values()))
        value = rng.randrange(mapping.minimum, mapping.maximum + 1, mapping.step)
        cut = rng.randrange(80)
        match rng.randrange(10):
            case 0 | 1 | 2:
                actions.append(Poll(rng.choice(deliveries), bool(rng.getrandbits(1)), cut))
            case 3 | 4:
                actions.append(Write(mapping.property, rng.choice([value, -1, 0, 101, 2147483647])))
            case 5:
                actions.append(Notify(mapping.property, value, cut))
            case 6:
                actions.append(Noise(rng.choice(damage), cut))
            case 7:
                actions.append(Wait(rng.choice([0, 1, 2999, 3000, 3001, 4000, 5000])))
            case 8:
                actions.append(Restart())
            case _:
                # Bursts exercise the full queue, rather than almost always draining it.
                actions.extend(Write(5, rng.randrange(1, 101)) for _ in range(20))
    return Scenario(seed, actions[:steps])


class FaultPeer(Peer):
    def __init__(self, root: Path) -> None:
        super().__init__()
        self.root: Path = root

    def output_root(self) -> Path:
        return self.root


class Oracle:
    """Track admitted writes and observed channels, without predicting poll scheduling."""

    def __init__(self, peer: Peer) -> None:
        self.peer: Peer = peer
        self.observed: list[int] = list(peer.channels)
        self.device: dict[Property, int] = {p: m.minimum for p, m in MAPPINGS.items()}
        self.queued: deque[Write] = deque()
        self.refreshed: set[Property] = set()

    def channels(self) -> None:
        require(
            tuple(self.observed) == self.peer.channels,
            "observed-state",
            f"Expected {self.observed[:6]}, received {self.peer.channels[:6]}",
        )

    def uart(self, data: bytes, expected: str, updates: dict[int, int] | None = None) -> None:
        actual = self.peer.request("uart " + data.hex())
        require(self.peer.result == 0, "harness", f"UART injection returned {self.peer.result}")
        require(
            actual == expected, "uart-reply", f"{data!r}: expected {expected!r}, got {actual!r}"
        )
        for channel, value in (updates or {}).items():
            self.observed[channel] = value
        self.channels()

    def frame(
        self, data: bytes, expected: str, cut: int = 0, updates: dict[int, int] | None = None
    ) -> None:
        if cut and len(data) > 1:
            split = 1 + (cut - 1) % (len(data) - 1)
            self.uart(data[:split], "")
            data = data[split:]
        self.uart(data, expected, updates)

    def command(self, text: str) -> int:
        actual = self.peer.request("command " + text)
        require(not actual, "unsolicited-uart", f"Command {text!r} emitted {actual!r}")
        self.channels()
        return self.peer.result

    def setup(self) -> None:
        require(self.command("startDriver MIoT") == 0, "setup", "Driver did not start")
        self.uart(b"net\r", "unprov\r")
        for p, m in MAPPINGS.items():
            kind = "bool" if m.boolean else "int"
            command = f"miotMap 2 {p} {m.channel} {kind} {m.minimum} {m.maximum} {int(m.writable)} {m.step}"
            require(self.command(command) == 0, "setup", command)
            self.act(Notify(p, self.device[p]))

    def wait(self, milliseconds: int) -> None:
        actual = self.peer.request(f"advance {milliseconds}")
        require(not actual and self.peer.result == 0, "unsolicited-uart", repr(actual))
        self.channels()

    def poll(self, action: Poll) -> Property | None:
        # A new poll closes any unanswered previous request. Only accepted writes may leave.
        actual = self.peer.request("uart " + b"get_down\r".hex())
        require(self.peer.result == 0, "harness", "Poll injection failed")
        self.channels()
        if actual == "down none\r":
            require(not self.queued, "lost-write", "Driver became idle with accepted writes queued")
            return None
        tokens = actual.removesuffix("\r").split(" ")
        require(
            actual.endswith("\r")
            and len(tokens) in (4, 5)
            and tokens[:1] == ["down"]
            and tokens[1] in ("get_properties", "set_properties")
            and tokens[2] == "2"
            and tokens[3] in {str(p) for p in MAPPINGS},
            "request-shape",
            repr(actual),
        )
        mapping = next(m for m in MAPPINGS.values() if str(m.property) == tokens[3])
        prop = mapping.property
        write = tokens[1] == "set_properties"
        if write:
            require(bool(self.queued), "write-replay", repr(actual))
            wanted = self.queued.popleft()
            require(
                len(tokens) == 5
                and wanted.property == prop
                and tokens[4] == mapping.wire(wanted.value),
                "write-order",
                f"Expected {wanted}, received {actual!r}",
            )
            if action.apply:
                self.device[prop] = wanted.value
        else:
            require(len(tokens) == 4, "request-shape", repr(actual))
        reply = f"result 2 {prop} 0" + ("" if write else f" {mapping.wire(self.device[prop])}")
        updates = {} if write else {mapping.channel: self.device[prop]}
        expected = "ok\r"
        match action.delivery:
            case "drop":
                return prop
            case "late":
                self.wait(4000)
                expected, updates = "error\r", {}
            case "wrong-id":
                reply = reply.replace(f"2 {prop}", "99 99", 1)
                expected, updates = "error\r", {}
            case "error":
                reply, updates = f"result 2 {prop} -4005", {}
            case "reply" | "duplicate":
                pass
        self.frame((reply + "\r").encode(), expected, action.cut, updates)
        if updates:
            self.refreshed.add(prop)
        if action.delivery == "duplicate":
            self.frame((reply + "\r").encode(), "error\r", action.cut)
        return prop

    def act(self, action: Action) -> None:
        match action:
            case Write():
                m = MAPPINGS[action.property]
                value = m.wire(action.value) if m.accepts(action.value) else str(action.value)
                result = self.command(f"miotSet 2 {action.property} {value}")
                valid = m.accepts(action.value) and (action.value - m.minimum) % m.step == 0
                accepted = valid and m.writable and len(self.queued) < 16
                require((result == 0) == accepted, "write-admission", f"{action}: result={result}")
                if accepted:
                    self.queued.append(action)
            case Poll():
                _ = self.poll(action)
            case Notify():
                m = MAPPINGS[action.property]
                self.device[action.property] = action.value
                self.frame(
                    f"properties_changed 2 {action.property} {m.wire(action.value)}\r".encode(),
                    "ok\r",
                    action.cut,
                    {m.channel: action.value},
                )
            case Wait():
                self.wait(action.milliseconds)
            case Restart():
                self.frame(b"model fault.fixture\r", "ok\r")
                self.uart(b"net\r", "unprov\r")
                self.queued.clear()
            case Noise():
                match action.damage:
                    case "atomic":
                        data = f"properties_changed 2 1 {MAPPINGS[1].wire(1 - self.observed[1])} 2 5 invalid\r".encode()
                    case "overflow":
                        data = b"properties_changed 2 5 999999999999999999999999999\r"
                    case "binary":
                        data = b"properties_changed 2 1 \x00true\xff\r"
                    case "long":
                        data = b"x" * 600 + b"\r"
                    case "empty":
                        data = b"\r"
                    case "unknown":
                        data = b"not_a_command\r"
                    case "timeout":
                        self.uart(b"properties_changed 2 1 ", "")
                        self.wait(4000)
                        data = b"true\r"
                self.frame(data, "error\r", action.cut)
                # Check frame resynchronization immediately, including CRLF tolerance.
                self.uart(b"\nnet\r\n", "unprov\r")

    def recover(self) -> None:
        require(self.command("miotPoll") == 0, "recovery", "Cannot request fresh state")
        self.refreshed.clear()
        # No reset: recovery must drain admitted writes and reconcile every mapping.
        for _ in range(2 * len(self.queued) + 2 * len(MAPPINGS) + 3):
            prop = self.poll(Poll())
            if prop is None:
                require(
                    self.refreshed == set(MAPPINGS), "recovery", "Not all mappings were refreshed"
                )
                for p, m in MAPPINGS.items():
                    require(
                        self.peer.channels[m.channel] == self.device[p],
                        "recovery",
                        f"Property 2.{p}",
                    )
                return
        raise ViolationError("recovery", "Driver did not finish queued work within the poll bound")


def execute(binary: Path, directory: Path, scenario: Scenario) -> Failure | None:
    peer = FaultPeer(directory.parent)
    index = -1
    failure: Failure | None = None
    try:
        peer.start_peer(str(binary), str(directory))
        oracle = Oracle(peer)
        oracle.setup()
        for position, action in enumerate(scenario.actions):
            index = position
            oracle.act(action)
        index = len(scenario.actions)
        oracle.recover()
    except ViolationError as error:
        failure = Failure(error.check, index, str(error))
    except (AssertionError, RuntimeError, TimeoutError, ValueError, OSError) as error:
        failure = Failure(f"peer-{type(error).__name__}", index, str(error))
    finally:
        try:
            peer.close_peer()
        except RuntimeError as error:
            if failure is None:
                failure = Failure("peer-exit", index, str(error))
    return failure


def reduce_failure(
    scenario: Scenario, reproduces: Callable[[Scenario], bool], *, attempts: int = 80
) -> Scenario:
    """Bounded chunk deletion; each accepted reduction must reproduce the same check."""
    actions = scenario.actions[:]
    width = max(1, len(actions) // 2)
    while actions and attempts > 0:
        offset = 0
        changed = False
        while offset < len(actions) and attempts > 0:
            candidate = actions[:offset] + actions[offset + width :]
            attempts -= 1
            if reproduces(Scenario(scenario.seed, candidate)):
                actions, changed = candidate, True
            else:
                offset += width
        if width == 1:
            if not changed:
                break
        else:
            width = max(1, width // 2)
    return Scenario(scenario.seed, actions)
