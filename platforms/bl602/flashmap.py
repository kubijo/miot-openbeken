"""Summarise a BL602 flash dump: its partition table and which sectors hold data."""

import struct
import zlib
from pathlib import Path
from typing import Annotated, NamedTuple

import tyro
from rich.console import Console
from rich.table import Table

SECTOR = 4096
IMAGE_MAGIC = b"BFNP"
TABLE_MAGIC = b"BFPT"
TABLE_OFFSETS = (0xE000, 0xF000)
# Bouffalo SDK pt_table_config: magic, version, entry count, age, CRC-32 of the preceding fields.
# A CRC-32 of the entries follows the last entry.
TABLE_HEADER = struct.Struct("<4sHHII")
CRC = struct.Struct("<I")
# pt_table_entry_config: type, device, active index, name,
# two addresses, two maximum lengths, length, age.
TABLE_ENTRY = struct.Struct("<BBB9s2I2III")
# The SDK's PT_ENTRY_MAX.
MAX_ENTRIES = 16
CONSOLE = Console()


class Partition(NamedTuple):
    name: str
    type: int
    active: int
    addresses: tuple[int, int]
    max_lengths: tuple[int, int]


def partitions(dump: bytes, offset: int) -> tuple[list[Partition], bool] | None:
    """Return the partition table at offset and whether both CRCs match, or None without one.

    A table whose entry count is impossible or runs past the dump is returned empty and unmatched.
    """
    if len(dump) < offset + TABLE_HEADER.size:
        return None
    magic, _, count, _, header_crc = TABLE_HEADER.unpack_from(dump, offset)
    if magic != TABLE_MAGIC:
        return None
    start = offset + TABLE_HEADER.size
    end = start + count * TABLE_ENTRY.size
    if count > MAX_ENTRIES or len(dump) < end + CRC.size:
        return [], False
    entries = dump[start:end]
    (entries_crc,) = CRC.unpack_from(dump, end)
    header_ok = zlib.crc32(dump[offset : offset + TABLE_HEADER.size - CRC.size]) == header_crc
    table = [
        Partition(
            name.split(b"\0")[0].decode("ascii", "replace"),
            kind,
            active,
            (first, second),
            (first_max, second_max),
        )
        for kind, _, active, name, first, second, first_max, second_max, _, _ in (
            TABLE_ENTRY.unpack_from(entries, index * TABLE_ENTRY.size) for index in range(count)
        )
    ]
    return table, header_ok and zlib.crc32(entries) == entries_crc


def extents(dump: bytes) -> list[tuple[int, int, str]]:
    """Return (start, end, kind) runs of whole sectors: image, data, zero, or erased.

    Erased sectors read as 0xFF. An image run starts at a sector headed by IMAGE_MAGIC
    and continues through the following data sectors.
    """
    runs: list[tuple[int, int, str]] = []
    erased, zero = b"\xff" * SECTOR, bytes(SECTOR)
    for start in range(0, len(dump), SECTOR):
        sector = dump[start : start + SECTOR]
        if sector.startswith(IMAGE_MAGIC):
            runs.append((start, start + SECTOR, "image"))
            continue
        kind = "erased" if sector == erased else "zero" if sector == zero else "data"
        last = runs[-1][2] if runs else None
        if last == kind or (kind == "data" and last == "image"):
            runs[-1] = (runs[-1][0], start + SECTOR, runs[-1][2])
        else:
            runs.append((start, start + SECTOR, kind))
    return runs


def flashmap(dump_path: Annotated[Path, tyro.conf.Positional]) -> None:
    """Print the partition table copies and the image, data, zero, and erased regions of a dump.

    Args:
        dump_path: Full flash dump.
    """
    dump = dump_path.read_bytes()
    for offset in TABLE_OFFSETS:
        found = partitions(dump, offset)
        if found is None:
            CONSOLE.print(f"No partition table at 0x{offset:X}")
            continue
        entries, crc_ok = found
        table = Table("Name", "Type", "Active", "Address 0", "Address 1", "Max length")
        for entry in entries:
            table.add_row(
                entry.name,
                str(entry.type),
                str(entry.active),
                f"0x{entry.addresses[0]:06X}",
                f"0x{entry.addresses[1]:06X}",
                " / ".join(f"{length // 1024} KiB" for length in entry.max_lengths),
            )
        crc = "CRC ok" if crc_ok else "CRC mismatch"
        CONSOLE.print(f"Partition table at 0x{offset:X} ({crc})")
        CONSOLE.print(table)
    regions = Table("Start", "End", "Size", "Content")
    for start, end, kind in extents(dump):
        regions.add_row(f"0x{start:06X}", f"0x{end:06X}", f"{(end - start) // 1024} KiB", kind)
    CONSOLE.print(regions)


if __name__ == "__main__":
    tyro.cli(flashmap)
