"""Run the production BL602 build against the stock fan MCU in one Renode machine pair."""

import sys
from pathlib import Path

import tyro

_root = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(_root), str(_root / "tools")]
from common import ROOT
from renode.manage import BUILD, PeerMcu, check_peer

from devices.xiaomi.fan_p45.device import IMAGE, IMAGE_SHA256, PRESET, stock_image

HERE = Path(__file__).resolve().parent
PEER = PeerMcu(
    suite=HERE / "target.robot",
    test="Production BL602 Driver Controls The Stock MCU And Reconciles Channels",
    image=IMAGE,
    image_sha256=IMAGE_SHA256,
    startup=(PRESET, HERE / "p45-startup.bat"),
    fixtures=(
        HERE / "p45.repl",
        HERE / "p45.resource",
        HERE / "P45Controller.cs",
        HERE / "target.py",
        HERE.parent / "device.py",
        ROOT / "platforms/ht32/renode/HT32.cs",
        ROOT / "tools/renode/models/SerialLink.cs",
    ),
    passes=(
        "Production firmware startup and stock MCU handshake",
        "Power, speed, oscillation, and angle",
        "Ignored-write channel reconciliation",
    ),
)


def target(
    elf: Path = BUILD / "bl602_sharedApp.elf",
    flash: Path = BUILD / "whole_dts40M_pt2M_boot2release_ef4015.bin",
    *,
    wall_timeout: float = 120,
) -> None:
    """Check that the production MIoT driver controls the stock MCU and reconciles its channels.

    Build with `just dev::openbeken::manage build-bl602` first.

    Args:
        wall_timeout: Wall-clock budget in seconds, including model compilation.
    """
    _ = stock_image()
    check_peer(PEER, elf, flash, wall_timeout=wall_timeout)


if __name__ == "__main__":
    tyro.cli(target)
