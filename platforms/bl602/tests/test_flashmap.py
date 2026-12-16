import zlib

from platforms.bl602.flashmap import (
    CRC,
    MAX_ENTRIES,
    SECTOR,
    TABLE_ENTRY,
    TABLE_HEADER,
    TABLE_MAGIC,
    Partition,
    extents,
    partitions,
)


def table(entries: list[bytes], corrupt: bool = False) -> bytes:
    header = TABLE_HEADER.pack(TABLE_MAGIC, 0, len(entries), 0, 0)[: -CRC.size]
    body = b"".join(entries)
    entries_crc = zlib.crc32(body) ^ corrupt
    return header + CRC.pack(zlib.crc32(header)) + body + CRC.pack(entries_crc)


def test_extents_split_images_data_zero_and_erased_sectors() -> None:
    dump = b"BFNP" + bytes(SECTOR - 4) + b"\x01" * SECTOR + bytes(SECTOR) + b"\xff" * 2 * SECTOR
    assert extents(dump) == [
        (0, 2 * SECTOR, "image"),
        (2 * SECTOR, 3 * SECTOR, "zero"),
        (3 * SECTOR, 5 * SECTOR, "erased"),
    ]


def test_partitions_decode_entries_and_check_both_crcs() -> None:
    entry = TABLE_ENTRY.pack(0, 0, 1, b"FW", 0x10000, 0x190000, 0x180000, 0x180000, 0, 0)
    dump = b"\xff" * 16 + table([entry])
    assert partitions(dump, 16) == (
        [Partition("FW", 0, 1, (0x10000, 0x190000), (0x180000, 0x180000))],
        True,
    )
    assert partitions(b"\xff" * 16 + table([entry], corrupt=True), 16) == (
        [Partition("FW", 0, 1, (0x10000, 0x190000), (0x180000, 0x180000))],
        False,
    )
    assert partitions(b"\xff" * 64, 16) is None


def test_partitions_reject_truncated_and_oversized_tables() -> None:
    entry = TABLE_ENTRY.pack(0, 0, 1, b"FW", 0x10000, 0x190000, 0x180000, 0x180000, 0, 0)
    complete = table([entry])
    assert partitions(complete[: TABLE_HEADER.size - 1], 0) is None
    assert partitions(complete[:-1], 0) == ([], False)
    assert partitions(table([entry] * (MAX_ENTRIES + 1)), 0) == ([], False)
