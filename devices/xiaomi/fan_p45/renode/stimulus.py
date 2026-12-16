"""Typed GPIO requests and read-only network observations for the pinned MCU image."""

from typing import Annotated, Literal

import msgspec

type NetworkState = Literal["uap", "offline", "local", "cloud", "unprov"]
NETWORK_STATES: dict[NetworkState, int] = {
    "uap": 1,
    "offline": 2,
    "local": 3,
    "cloud": 4,
    "unprov": 5,
}


class NetworkObservation(msgspec.Struct):
    state: NetworkState
    sent_ns: int
    observed_ns: int
    milliseconds: int
    source: Literal["announcement", "query"]


class ButtonRequest(msgspec.Struct, forbid_unknown_fields=True):
    id: Annotated[str, msgspec.Meta(pattern=r"^[a-f0-9]{32}$")]


class ButtonRelease(msgspec.Struct):
    id: str
    pressed_milliseconds: int
    released_milliseconds: int
    monotonic_ns: int
