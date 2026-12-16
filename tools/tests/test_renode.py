"""Guard against executing mismatched firmware or an unverified external ROM."""

import struct
from pathlib import Path

import pytest

from tools.renode.manage import APP_ENTRY, APP_OFFSET, checked_rom, validate_artifacts


def artifact_pair() -> tuple[bytes, bytes]:
    # ELF32 with one executable PT_LOAD segment containing a RISC-V NOP.
    header = struct.pack(
        "<16sHHIIIIIHHHHHH",
        b"\x7fELF\x01\x01\x01" + bytes(9),
        2,
        243,
        1,
        APP_ENTRY,
        52,
        0,
        0,
        52,
        32,
        1,
        0,
        0,
        0,
    )
    segment = struct.pack("<IIIIIIII", 1, 84, APP_ENTRY, APP_ENTRY, 4, 4, 5, 4)
    code = bytes.fromhex("13000000")
    return header + segment + code, b"BFNP" + bytes(APP_OFFSET - 4) + code


def test_artifact_pair_requires_identical_loadable_bytes() -> None:
    elf, flash = artifact_pair()
    validate_artifacts(elf, flash)
    with pytest.raises(ValueError, match="do not match"):
        validate_artifacts(elf, flash[:-1] + b"\xff")


@pytest.mark.parametrize("size", [0, 20, 51, 70, 87])
def test_truncated_elf_cannot_pass(size: int) -> None:
    elf, flash = artifact_pair()
    with pytest.raises(ValueError):
        validate_artifacts(elf[:size], flash)


def test_different_architecture_cannot_pass() -> None:
    elf, flash = artifact_pair()
    with pytest.raises(ValueError, match="RISC-V"):
        validate_artifacts(elf[:18] + b"\x28\x00" + elf[20:], flash)


def test_missing_flash_boot_header_cannot_pass() -> None:
    elf, flash = artifact_pair()
    with pytest.raises(ValueError, match="boot header"):
        validate_artifacts(elf, bytes(4) + flash[4:])


def test_cached_rom_is_revalidated(tmp_path: Path) -> None:
    rom = tmp_path / "rom.bin"
    rom.write_bytes(bytes(0x20000))
    with pytest.raises(ValueError, match="SHA-256"):
        checked_rom(rom)
