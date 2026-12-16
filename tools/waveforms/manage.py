"""Read-only discovery of the native WaveForms runtime and connected devices."""

import ctypes
import os
from collections.abc import Callable
from pathlib import Path
from typing import cast

import msgspec
import tyro
from rich.console import Console
from rich.table import Table


class Device(msgspec.Struct, frozen=True):
    index: int
    name: str
    serial: str


class Probe(msgspec.Struct, frozen=True):
    version: str
    devices: list[Device]


def probe() -> Probe:
    error_log = Path("DebugErc.log")
    previous_errors = error_log.read_bytes() if error_log.exists() else b""
    library = ctypes.CDLL(os.environ.get("DWF_LIBRARY", "libdwf.so"))

    def call(name: str, *arguments: object) -> None:
        function = cast(Callable[..., int], getattr(library, name))
        if not function(*arguments):
            error = ctypes.create_string_buffer(512)
            get_error = cast(Callable[..., int], library.FDwfGetLastErrorMsg)
            _ = get_error(error)
            raise RuntimeError(f"{name}: {error.value.decode(errors='replace')}")

    version = ctypes.create_string_buffer(32)
    call("FDwfGetVersion", version)
    count = ctypes.c_int()
    call("FDwfEnum", ctypes.c_int(0), ctypes.byref(count))
    devices: list[Device] = []
    for index in range(count.value):
        name = ctypes.create_string_buffer(64)
        serial = ctypes.create_string_buffer(32)
        call("FDwfEnumDeviceName", ctypes.c_int(index), name)
        call("FDwfEnumSN", ctypes.c_int(index), serial)
        devices.append(
            Device(
                index, name.value.decode(errors="replace"), serial.value.decode(errors="replace")
            )
        )
    current_errors = error_log.read_bytes() if error_log.exists() else b""
    if current_errors != previous_errors:
        raise RuntimeError(f"Adept wrote runtime errors to {error_log.resolve()}")
    return Probe(version.value.decode(errors="replace"), devices)


def main(*, json: bool = False) -> None:
    """Report runtime and device enumeration; zero devices is valid before delivery.

    Args:
        json: Emit a machine-readable result.
    """
    console = Console()
    try:
        result = probe()
    except (OSError, RuntimeError) as error:
        console.print(str(error), style="red", markup=False)
        raise SystemExit(1) from error
    if json:
        print(msgspec.json.encode(result).decode())
        return
    console.print(f"WaveForms SDK {result.version}")
    table = Table("Index", "Device", "Serial")
    for device in result.devices:
        table.add_row(str(device.index), device.name, device.serial)
    console.print(table)
    if not result.devices:
        console.print(
            "No devices detected. Runtime loaded; physical USB access remains unverified."
        )


if __name__ == "__main__":
    tyro.cli(main)
