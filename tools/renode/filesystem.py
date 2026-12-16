"""Seed only the production image's media partition with an ordinary startup script."""

import fcntl
import struct
import sys
import zlib
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

import tyro

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import ROOT, run, show_path
from renode.manage import BUILD, FLASH_CAPACITY, STATE

HERE = Path(__file__).resolve().parent
SOURCE = ROOT / "repos/OpenBK7231T_App/src/littlefs"


@dataclass(frozen=True)
class Partition:
    name: str
    device: int
    active: int
    addresses: tuple[int, int]
    sizes: tuple[int, int]


def partitions(data: bytes, offset: int) -> tuple[Partition, ...]:
    """Validate a SDK BFPT table before using any offsets to modify a data partition."""
    if offset + 16 > len(data) or data[offset : offset + 4] != b"BFPT":
        raise ValueError("Missing SDK partition table")
    count = int.from_bytes(data[offset + 6 : offset + 8], "little")
    end = offset + 16 + count * 36
    if not 1 <= count <= 16 or end + 4 > len(data):
        raise ValueError("Invalid SDK partition count or truncated table")
    if zlib.crc32(data[offset : offset + 12]) != int.from_bytes(
        data[offset + 12 : offset + 16], "little"
    ) or zlib.crc32(data[offset + 16 : end]) != int.from_bytes(data[end : end + 4], "little"):
        raise ValueError("SDK partition table CRC mismatch")
    result: list[Partition] = []
    for start in range(offset + 16, end, 36):
        entry = struct.unpack_from("<BBB9s6I", data, start)
        _, device, active, name, address0, address1, size0, size1, _, _ = entry
        if active > 1 or b"\0" not in name:
            raise ValueError("Invalid SDK partition entry")
        result.append(
            Partition(
                name.split(b"\0", 1)[0].decode("ascii"),
                device,
                active,
                (address0, address1),
                (size0, size1),
            )
        )
    return tuple(result)


def media_partition(data: bytes, capacity: int = FLASH_CAPACITY) -> tuple[int, int]:
    if not 0x11000 < len(data) <= capacity or data[:4] != b"BFNP":
        raise ValueError("Expected the complete production flash image")
    entries = partitions(data, 0xE000)
    if entries != partitions(data, 0xF000):
        raise ValueError("Partition table copies disagree; refusing to seed an ambiguous image")
    found = [entry for entry in entries if entry.name == "media"]
    if len(found) != 1:
        raise ValueError("Expected exactly one media partition")
    media = found[0]
    start, size = media.addresses[media.active], media.sizes[media.active]
    if (
        media.device != 0
        or start < 0x11000
        or start % 4096
        or size % 4096
        or size < 0x4000
        or start + size > capacity
    ):
        raise ValueError("Invalid media partition bounds or device")
    for entry in entries:
        if entry is media:
            continue
        for address, length in zip(entry.addresses, entry.sizes, strict=True):
            if length and start < address + length and address < start + size:
                raise ValueError("Media overlaps another SDK partition")
    return start, size


def seed(
    startup: Path,
    flash: Path = BUILD / "whole_dts40M_pt2M_boot2release_ef4015.bin",
    output: Path = STATE / "configured-flash.bin",
    capacity: int = FLASH_CAPACITY,
) -> None:
    """Create a configured copy; the firmware executable and source image stay intact.

    Args:
        capacity: Flash size to pad to; the default matches the emulator's flash model.
    """
    work = STATE / "filesystem"
    work.mkdir(parents=True, exist_ok=True)
    with (work / "run.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("Another startup filesystem build is active") from error
        _seed(startup, flash, output, work, capacity)


def _seed(startup: Path, flash: Path, output: Path, work: Path, capacity: int) -> None:
    flash, output = flash.resolve(), output.resolve()
    if flash == output:
        raise ValueError("Output must differ from the production source image")
    data = flash.read_bytes()
    start, size = media_partition(data, capacity)
    # The SDK omits trailing erased sectors; pad them as erased flash.
    data = data.ljust(capacity, b"\xff")
    script = startup.read_bytes()
    if (
        not 0 < len(script) <= 65536
        or not script.endswith(b"\n")
        or any(byte not in (9, 10, 13) and not 32 <= byte < 127 for byte in script)
    ):
        raise ValueError("Expected a bounded ASCII startup script ending with a newline")
    executable = work / "filesystem"
    run(
        [
            "gcc",
            "-std=c99",
            "-O2",
            "-Wall",
            "-Wextra",
            "-DLFS_NO_MALLOC",
            f"-I{SOURCE}",
            HERE / "filesystem.c",
            SOURCE / "lfs.c",
            SOURCE / "lfs_util.c",
            "-o",
            executable,
        ],
        cwd=ROOT,
        log=work / "build.log",
        label="Build LittleFS helper",
    )
    # The partition holds the script, which may carry credentials, so it lives only as long as this call.
    with TemporaryDirectory(dir=work) as scratch:
        image = Path(scratch) / "media.bin"
        run(
            [executable, startup.resolve(), image, str(size)],
            cwd=ROOT,
            log=work / "seed.log",
            label="Create and verify startup filesystem",
        )
        filesystem = image.read_bytes()
    if len(filesystem) != size:
        raise ValueError("Filesystem generator returned the wrong partition size")
    configured = data[:start] + filesystem + data[start + size :]
    if configured[:start] != data[:start] or configured[start + size :] != data[start + size :]:
        raise AssertionError("Configuration changed bytes outside the media partition")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".tmp")
    temporary.unlink(missing_ok=True)
    temporary.touch(mode=0o600)
    temporary.write_bytes(configured)
    temporary.replace(output)
    show_path("Startup", startup)
    show_path("Flash", output)


if __name__ == "__main__":
    tyro.cli(seed)
