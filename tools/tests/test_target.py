"""Reject unsafe data-partition edits and unsupported target evidence claims."""

import io
import struct
import xml.etree.ElementTree as ET
import zlib
from collections.abc import Iterable
from itertools import pairwise
from pathlib import Path

import pytest
from rich.console import Console

from tools.renode import manage
from tools.renode.filesystem import media_partition
from tools.renode.manage import FLASH_CAPACITY, PeerMcu, check, check_peer, checked_target_report
from tools.tests.test_renode import artifact_pair

TEST = "Peer Controls The MCU"


def configured_table(media_start: int = 0x170000) -> bytes:
    entries = struct.pack(
        "<BBB9s6I", 0, 0, 0, b"FW", 0x11000, 0, 0x100000, 0, 0x100000, 0
    ) + struct.pack("<BBB9s6I", 2, 0, 0, b"media", media_start, 0, 0x79000, 0, 0, 0)
    header = struct.pack("<4sHHI", b"BFPT", 0, 2, 0)
    table = header + struct.pack("<I", zlib.crc32(header)) + entries
    table += struct.pack("<I", zlib.crc32(entries))
    data = bytearray(FLASH_CAPACITY)
    data[:4] = b"BFNP"
    for offset in (0xE000, 0xF000):
        data[offset : offset + len(table)] = table
    return bytes(data)


def test_media_partition_requires_matching_valid_tables() -> None:
    image = configured_table()
    assert media_partition(image) == (0x170000, 0x79000)
    damaged = bytearray(image)
    damaged[0xF018] ^= 1
    with pytest.raises(ValueError, match="CRC"):
        media_partition(bytes(damaged))


@pytest.mark.parametrize("address", [0x11000, 0x170001, 0x1F0000])
def test_media_cannot_overlap_code_or_escape_flash(address: int) -> None:
    with pytest.raises(ValueError):
        media_partition(configured_table(address))


def test_media_bounds_follow_the_requested_flash_capacity() -> None:
    four_mib = configured_table(0x1F0000).ljust(2 * FLASH_CAPACITY, b"\xff")
    assert media_partition(four_mib, 2 * FLASH_CAPACITY) == (0x1F0000, 0x79000)
    with pytest.raises(ValueError, match="complete production flash image"):
        media_partition(four_mib)


def test_table_copies_cannot_choose_different_media_partitions() -> None:
    image = bytearray(configured_table())
    other = configured_table(0x160000)
    image[0xF000:0x10000] = other[0xF000:0x10000]
    with pytest.raises(ValueError, match="disagree"):
        media_partition(bytes(image))


def target_report(
    status: str = "PASS", suite_status: str = "PASS", duplicate: bool = False
) -> bytes:
    root = ET.Element("robot")
    suite = ET.SubElement(root, "suite", name="target")
    test = ET.SubElement(suite, "test", name=TEST)
    ET.SubElement(test, "status", status=status)
    ET.SubElement(suite, "status", status=suite_status)
    if duplicate:
        suite.append(test)
    ET.SubElement(ET.SubElement(root, "statistics"), "suite")
    return ET.tostring(root)


def test_only_the_completed_target_check_can_produce_evidence() -> None:
    checked_target_report(target_report(), TEST)
    for status in ("FAIL", "SKIP", "NOT RUN"):
        with pytest.raises(ValueError):
            checked_target_report(target_report(status), TEST)
    with pytest.raises(ValueError):
        checked_target_report(target_report(suite_status="FAIL"), TEST)
    with pytest.raises(ValueError):
        checked_target_report(target_report(duplicate=True), TEST)
    with pytest.raises(ValueError):
        checked_target_report(target_report(), "Another Test")
    with pytest.raises(ValueError):
        checked_target_report(b"<robot><suite><status status='PASS'/></suite></robot>", TEST)


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), float("inf")])
def test_wall_clock_budget_must_be_finite_and_positive(timeout: float) -> None:
    with pytest.raises(ValueError, match="Wall-clock timeout"):
        check(wall_timeout=timeout)


def test_failure_display_includes_the_actual_robot_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    terminal = io.StringIO()
    monkeypatch.setattr(manage, "CONSOLE", Console(file=terminal, width=100))
    root = ET.fromstring(target_report(status="FAIL", suite_status="FAIL"))
    status = root.find("suite/test/status")
    assert status is not None
    status.text = "Test timeout 1 second exceeded."
    report = tmp_path / "report.xml"
    report.write_bytes(ET.tostring(root))
    manage.show_failed_tests(report)
    assert "Test timeout 1 second exceeded." in terminal.getvalue()
    assert "Renode check failed" in terminal.getvalue()


@pytest.mark.parametrize(
    "changed",
    [
        None,
        "application.elf",
        "firmware.bin",
        "rom.bin",
        "mcu.bin",
        "platforms/bl602/renode/BL602.cs",
        "tools/renode/package.nix",
        "tools/renode/filesystem.py",
        "tools/renode/filesystem.c",
        "peer/target.robot",
        "peer/preset.bat",
        "peer/startup.bat",
        "peer/mcu.repl",
        "config/renode.ini",
        "tools/common.py",
    ],
)
def test_evidence_uses_snapshots_and_rejects_inputs_changed_during_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    changed: str | None,
) -> None:
    here = tmp_path / "tools/renode"
    for name in (
        "startup.resource",
        "filesystem.py",
        "filesystem.c",
        "manage.py",
        "package.nix",
    ):
        path = here / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture\n")
    for name in (
        "platforms/bl602/renode/BL602.cs",
        "platforms/bl602/renode/bl602.repl",
        "config/renode.ini",
        "tools/common.py",
        "repos/OpenBK7231T_App/src/littlefs/lfs.c",
        "repos/OpenBK7231T_App/src/littlefs/lfs.h",
        "repos/OpenBK7231T_App/src/littlefs/lfs_util.c",
        "repos/OpenBK7231T_App/src/littlefs/lfs_util.h",
        "repos/OpenBK7231T_App/src/logging/logging.h",
        "peer/target.robot",
        "peer/preset.bat",
        "peer/startup.bat",
        "peer/mcu.repl",
    ):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture\n")
    elf_data, flash_data = artifact_pair()
    expected = {"ELF": elf_data, "FLASH": flash_data, "ROM": b"mask ROM", "IMAGE": b"stock MCU"}
    for name, data in zip(
        ("application.elf", "firmware.bin", "rom.bin", "mcu.bin"),
        expected.values(),
        strict=True,
    ):
        (tmp_path / name).write_bytes(data)
    state = here / ".state"
    monkeypatch.setattr(manage, "ROOT", tmp_path)
    monkeypatch.setattr(manage, "HERE", here)
    monkeypatch.setattr(manage, "PLATFORM", tmp_path / "platforms/bl602/renode")
    monkeypatch.setattr(manage, "STATE", state)
    monkeypatch.setattr(manage, "ROM_SIZE", len(expected["ROM"]))
    monkeypatch.setattr(manage, "ROM_SHA256", manage.digest(expected["ROM"]))
    peer = tmp_path / "peer"
    spec = PeerMcu(
        suite=peer / "target.robot",
        test=TEST,
        image=tmp_path / "mcu.bin",
        image_sha256=manage.digest(expected["IMAGE"]),
        startup=(peer / "preset.bat", peer / "startup.bat"),
        fixtures=(peer / "mcu.repl",),
        passes=("Peer controls",),
    )

    def cached_rom(_path: Path) -> Path:
        return tmp_path / "rom.bin"

    def seed(startup: Path, flash: Path, output: Path) -> None:
        assert startup.is_relative_to(state / "target-inputs")
        assert flash.is_relative_to(state / "target-inputs")
        assert startup.read_bytes() == b"fixture\nfixture\n"
        output.write_bytes(flash.read_bytes())

    def passing_run(args: Iterable[str | Path], **_kwargs: object) -> None:
        command = list(map(str, args))
        variables = {
            item.split(":", 1)[0]: Path(item.split(":", 1)[1])
            for flag, item in pairwise(command)
            if flag == "--variable"
        }
        if changed:
            path = tmp_path / changed
            path.write_bytes(path.read_bytes() + b"changed")
        for name, data in expected.items():
            assert variables[name].is_relative_to(state / "target-inputs")
            assert variables[name].read_bytes() == data
        results = state / "target-results"
        results.mkdir()
        (results / "robot_output.xml").write_bytes(target_report())

    monkeypatch.setattr(manage, "checked_rom", cached_rom)
    monkeypatch.setattr("renode.filesystem.seed", seed)
    monkeypatch.setattr(manage, "run", passing_run)
    state.mkdir()
    evidence = state / "target-evidence.json"
    evidence.write_text("stale evidence")
    if changed:
        with pytest.raises(ValueError, match="Input changed"):
            check_peer(spec, tmp_path / "application.elf", tmp_path / "firmware.bin")
        assert not evidence.exists()
    else:
        check_peer(spec, tmp_path / "application.elf", tmp_path / "firmware.bin")
        assert evidence.exists()
