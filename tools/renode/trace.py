"""The UART exchange record shared by the lab and its checks."""

from typing import Annotated

import msgspec


class Exchange(msgspec.Struct, omit_defaults=True):
    milliseconds: Annotated[int, msgspec.Meta(ge=0)]
    received: str
    sent: str
    # Host monotonic clock at MCU delivery, before the driver processes the line.
    # Older traces remain readable, but cannot supply wall-clock measurements.
    monotonic_ns: Annotated[int, msgspec.Meta(ge=0)] = 0
