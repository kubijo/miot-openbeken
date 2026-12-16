"""Reject incompatible application mappings before attempting native MCU execution."""

import fcntl
import hashlib
import sys
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from pathlib import Path
from typing import cast

import msgspec
import pytest
from robot.api import TestSuiteBuilder as RobotSuiteBuilder

from devices.xiaomi.fan_p45.device import FETCH_IMAGE, IMAGE, LOAD_ADDRESS, stock_image
from devices.xiaomi.fan_p45.renode import mcu
from devices.xiaomi.fan_p45.renode.mcu import validate_image
from tools import common
from tools.ghidra import mcu as ghidra_mcu
from tools.ghidra.mcu import inspect_image

MISSING_IMAGE = f"The stock MCU image is missing. {FETCH_IMAGE}"
needs_stock_image = pytest.mark.skipif(not IMAGE.is_file(), reason=MISSING_IMAGE)


@pytest.fixture(scope="module")
def image() -> Path:
    if not IMAGE.is_file():
        pytest.skip(MISSING_IMAGE)
    return stock_image()


def test_reference_vectors_select_the_reset_veneer_at_its_link_address(image: Path) -> None:
    inspection = validate_image(image.read_bytes())
    assert inspection.load_address == 0xC00
    assert inspection.stack_pointer == 0x20000CC8
    assert inspection.reset_handler == 0xCAD
    assert inspection.vectors[41:] == [0x239D, 0x2401]


def test_zero_based_mapping_does_not_select_the_actual_reset_code(image: Path) -> None:
    with pytest.raises(ValueError, match="Link address"):
        _ = inspect_image(image.read_bytes(), load_address=0)


@pytest.mark.parametrize("payload", [b"", b"\xff" * 0xC0])
def test_invalid_vector_boundaries_are_rejected(payload: bytes) -> None:
    with pytest.raises(ValueError):
        _ = inspect_image(payload, LOAD_ADDRESS)


def test_changed_firmware_is_rejected_before_emulation(image: Path) -> None:
    changed = bytearray(image.read_bytes())
    changed[-1] ^= 1
    with pytest.raises(ValueError, match="verified stock reference"):
        _ = validate_image(bytes(changed))


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), float("inf")])
def test_invalid_wall_clock_budget_is_rejected(timeout: float) -> None:
    with pytest.raises(ValueError, match="Wall-clock timeout"):
        mcu.check(wall_timeout=timeout)


def robot_report(tests: Iterable[str] = mcu.EXPECTED_TESTS) -> bytes:
    root = ET.Element("robot")
    suites: dict[str, ET.Element] = {}
    for full_name in tests:
        suite_name, _, test_name = full_name.partition(".")
        if suite_name not in suites:
            suites[suite_name] = ET.SubElement(root, "suite", name=suite_name)
        suite = suites[suite_name]
        test = ET.SubElement(suite, "test", name=test_name)
        _ = ET.SubElement(test, "status", status="PASS")
    for suite in suites.values():
        _ = ET.SubElement(suite, "status", status="PASS")
    statistics = ET.SubElement(root, "statistics")
    _ = ET.SubElement(statistics, "suite")
    return ET.tostring(root)


def fake_batches(monkeypatch: pytest.MonkeyPatch) -> list[mcu.BatchName]:
    calls: list[mcu.BatchName] = []

    def produce_results(*args: object, **kwargs: object) -> None:
        command = cast(list[str | Path], args[0])
        log = kwargs["log"]
        assert isinstance(log, Path)
        if command[0] == sys.executable:
            assert command[1:3] == ["-m", "robot.rebot"]
            # Exercise the real Robot combiner with synthetic test reports.
            common.run(command, log=log, label="Combine test reports", timeout=10)
            return
        assert "renode-test" in command
        config = Path(command[command.index("--renode-config") + 1])
        assert config.read_bytes() == (common.ROOT / "config/renode.ini").read_bytes()
        config.write_bytes(config.read_bytes() + b"\n[runtime-defaults]\ngenerated = True\n")
        name: mcu.BatchName = next(name for name in mcu.BATCHES if name == log.parent.name)
        calls.append(name)
        log.write_text("")
        report = ET.fromstring(robot_report(mcu.batch_tests(name)))
        suite = report[0]
        suite.set("source", str(mcu.HERE / f"{suite.get('name')}.robot"))
        suite.set("name", "Test Suite")
        (log.parent / "robot_output.xml").write_bytes(ET.tostring(report))

    monkeypatch.setattr(mcu, "run", produce_results)
    return calls


def test_batches_partition_the_complete_test_set() -> None:
    tests = [test for name in mcu.BATCHES for test in mcu.batch_tests(name)]
    assert all(mcu.batch_tests(name) for name in mcu.BATCHES)
    assert len(tests) == len(mcu.EXPECTED_TESTS)
    assert frozenset(tests) == mcu.EXPECTED_TESTS


@pytest.mark.parametrize(
    "suite_name", sorted({name.partition(".")[0] for name in mcu.EXPECTED_TESTS})
)
def test_expected_checks_match_the_parsed_robot_suites(suite_name: str) -> None:
    suite = RobotSuiteBuilder().build(mcu.HERE / f"{suite_name}.robot")
    actual = {f"{suite_name}.{test.name}" for test in suite.tests}
    expected = {name for name in mcu.EXPECTED_TESTS if name.startswith(suite_name + ".")}
    assert actual == expected
    assert len(suite.tests) == len(expected)


def test_report_requires_the_complete_expected_test_set() -> None:
    assert mcu.passed_tests(robot_report()) == sorted(mcu.EXPECTED_TESTS)
    incomplete = sorted(mcu.EXPECTED_TESTS)[1:]
    with pytest.raises(ValueError, match="exactly the required tests"):
        _ = mcu.passed_tests(robot_report(incomplete))
    duplicated = [*mcu.EXPECTED_TESTS, next(iter(mcu.EXPECTED_TESTS))]
    with pytest.raises(ValueError, match="exactly the required tests"):
        _ = mcu.passed_tests(robot_report(duplicated))


@pytest.mark.parametrize("source", ["", "/tmp/unrelated.robot", "/tmp/p45.txt"])
def test_renamed_single_suite_needs_the_correct_source_identity(source: str) -> None:
    expected = mcu.batch_tests("controls")
    report = ET.fromstring(robot_report(expected))
    report[0].set("name", "Test Suite")
    report[0].set("source", source)
    with pytest.raises(ValueError):
        _ = mcu.passed_tests(ET.tostring(report), expected)


@pytest.mark.parametrize("status", ["FAIL", "SKIP", "NOT RUN"])
def test_failed_or_skipped_results_cannot_produce_evidence(status: str) -> None:
    report = ET.fromstring(robot_report())
    outcome = report.find("suite/test/status")
    assert outcome is not None
    outcome.set("status", status)
    with pytest.raises(ValueError, match="test did not pass"):
        _ = mcu.passed_tests(ET.tostring(report))


def test_failed_suite_teardown_cannot_produce_evidence() -> None:
    report = ET.fromstring(robot_report())
    outcome = report.find("suite/status")
    assert outcome is not None
    outcome.set("status", "FAIL")
    with pytest.raises(ValueError, match="suite did not pass"):
        _ = mcu.passed_tests(ET.tostring(report))


@needs_stock_image
def test_successful_exit_cannot_reuse_an_old_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mcu, "STATE", tmp_path)
    evidence = tmp_path / "evidence.json"
    evidence.write_text("old success")
    results = tmp_path / "batches/peripherals"
    results.mkdir(parents=True)
    report = results / "robot_output.xml"
    report.write_bytes(robot_report(mcu.batch_tests("peripherals")))

    def no_results(*args: object, **kwargs: object) -> None:
        (results / "check.log").write_text("")

    monkeypatch.setattr(mcu, "run", no_results)
    with pytest.raises(FileNotFoundError, match=r"robot_output\.xml"):
        mcu.check()
    assert not evidence.exists()
    assert not report.exists()


@needs_stock_image
def test_partial_batch_cannot_publish_complete_evidence_and_is_reused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mcu, "STATE", tmp_path)
    calls = fake_batches(monkeypatch)
    mcu.check(batch="controls")
    assert not (tmp_path / "evidence.json").exists()
    assert (tmp_path / "batches/controls/passed.json").exists()
    mcu.check(batch="controls")
    assert calls == ["controls"]
    mcu.check(batch="controls", refresh=True)
    assert calls == ["controls", "controls"]


@needs_stock_image
def test_complete_batches_are_combined_with_robot_and_revalidated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mcu, "STATE", tmp_path)
    calls = fake_batches(monkeypatch)
    mcu.check()
    evidence = msgspec.json.decode((tmp_path / "evidence.json").read_bytes(), type=mcu.Evidence)
    assert calls == list(mcu.BATCHES)
    assert evidence.passed_tests == sorted(mcu.EXPECTED_TESTS)
    assert set(evidence.batch_report_sha256) == set(mcu.BATCHES)
    assert (
        evidence.report_sha256
        == hashlib.sha256((tmp_path / "results/robot_output.xml").read_bytes()).hexdigest()
    )


@needs_stock_image
def test_failed_batch_keeps_other_receipts_and_resumes_only_missing_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mcu, "STATE", tmp_path)
    _ = fake_batches(monkeypatch)
    mcu.check(batch="controls")
    previous = (tmp_path / "batches/controls/passed.json").read_bytes()
    (tmp_path / "evidence.json").write_text("old complete success")

    def failure(*args: object, **kwargs: object) -> None:
        raise common.CommandTimeoutError("MCU batch", 1)

    monkeypatch.setattr(mcu, "run", failure)
    with pytest.raises(common.CommandTimeoutError):
        mcu.check(batch="controller-health")
    assert not (tmp_path / "evidence.json").exists()
    assert not (tmp_path / "batches/controller-health/passed.json").exists()
    assert (tmp_path / "batches/controls/passed.json").read_bytes() == previous
    calls = fake_batches(monkeypatch)
    mcu.check()
    assert calls == [name for name in mcu.BATCHES if name != "controls"]
    assert (tmp_path / "evidence.json").exists()


@needs_stock_image
@pytest.mark.parametrize("changed", ["report", "metadata", "fixture", "missing-test", "teardown"])
def test_changed_or_incomplete_cached_batch_is_rerun(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changed: str
) -> None:
    monkeypatch.setattr(mcu, "STATE", tmp_path)
    calls = fake_batches(monkeypatch)
    mcu.check(batch="controls")
    directory = tmp_path / "batches/controls"
    if changed == "report":
        (directory / "robot_output.xml").write_bytes(b"invalid")
    elif changed == "metadata":
        (directory / "passed.json").write_bytes(b"invalid")
    elif changed == "fixture":
        monkeypatch.setattr(mcu, "fixture_hashes", lambda: {"model": "changed"})
    else:
        root = ET.fromstring(robot_report(mcu.batch_tests("controls")))
        if changed == "missing-test":
            root[0].remove(root[0][0])
        else:
            status = root.find("suite/status")
            assert status is not None
            status.set("status", "FAIL")
        report_data = ET.tostring(root)
        (directory / "robot_output.xml").write_bytes(report_data)
        record = msgspec.json.decode(
            (directory / "passed.json").read_bytes(), type=mcu.BatchEvidence
        )
        record.report_sha256 = hashlib.sha256(report_data).hexdigest()
        common.write_json(directory / "passed.json", record)
    mcu.check(batch="controls")
    assert calls == ["controls", "controls"]


def test_invalid_image_removes_old_success_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mcu, "STATE", tmp_path)
    evidence = tmp_path / "evidence.json"
    evidence.write_text("old success")
    image = tmp_path / "invalid.bin"
    image.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="verified stock reference"):
        mcu.check(image)
    assert not evidence.exists()


def test_concurrent_check_cannot_replace_an_active_runs_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mcu, "STATE", tmp_path)
    with (tmp_path / "run.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(RuntimeError, match="Another MCU check or probe"):
            mcu.check()


@needs_stock_image
def test_changed_fixture_invalidates_passing_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mcu, "STATE", tmp_path)
    snapshots = iter([{"model": "before"}, {"model": "after"}])

    def hashes() -> dict[str, str]:
        return next(snapshots)

    def passing_results(*args: object, **kwargs: object) -> None:
        results = tmp_path / "batches/peripherals"
        (results / "check.log").write_text("")
        (results / "robot_output.xml").write_bytes(robot_report(mcu.batch_tests("peripherals")))

    monkeypatch.setattr(mcu, "fixture_hashes", hashes)
    monkeypatch.setattr(mcu, "run", passing_results)
    with pytest.raises(RuntimeError, match="changed during execution"):
        mcu.check()
    assert not (tmp_path / "evidence.json").exists()


def test_invalid_inspection_cannot_leave_old_success_outputs(
    image: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ghidra_mcu, "STATE", tmp_path)
    outputs = ["instructions.txt", "functions.c", "complete.txt", "inspection.json"]
    for name in outputs:
        (tmp_path / name).write_text("old success")
    with pytest.raises(ValueError, match="Link address"):
        ghidra_mcu.analyze(image, load_address=0)
    assert all(not (tmp_path / name).exists() for name in outputs)


def test_partial_export_cannot_produce_inspection_metadata(
    image: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ghidra_mcu, "STATE", tmp_path)

    def incomplete_export(*args: object, **kwargs: object) -> None:
        (tmp_path / "instructions.txt").write_text("partial")
        (tmp_path / "functions.c").write_text("partial")

    monkeypatch.setattr(ghidra_mcu, "run", incomplete_export)
    with pytest.raises(RuntimeError, match="did not export MCU code"):
        ghidra_mcu.analyze(image, load_address=LOAD_ADDRESS)
    assert not (tmp_path / "inspection.json").exists()
