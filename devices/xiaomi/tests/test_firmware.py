"""Check firmware download integrity and preservation of previously verified images."""

import hashlib
import io
from pathlib import Path

import msgspec
import pytest

from devices.xiaomi.cloud import fetch as fetch_module
from devices.xiaomi.cloud.api import CloudResponse, FirmwareInfo, write_private
from devices.xiaomi.cloud.manage import copy_firmware, obtain
from devices.xiaomi.cloud.models import device_name


def test_download_checks_published_digest_and_records_sha256(tmp_path: Path) -> None:
    payload = bytes(range(256)) * 8
    expected = hashlib.md5(payload, usedforsecurity=False).hexdigest()
    target = tmp_path / "image.bin"
    evidence = copy_firmware(io.BytesIO(payload), target, expected.upper())
    assert target.read_bytes() == payload
    assert evidence.size == len(payload)
    assert evidence.md5 == expected
    assert evidence.sha256 == hashlib.sha256(payload).hexdigest()


@pytest.mark.parametrize("payload", [b"", b"unexpected bytes"])
def test_bad_download_preserves_existing_image(tmp_path: Path, payload: bytes) -> None:
    target = tmp_path / "image.bin"
    target.write_bytes(b"previously verified image")
    with pytest.raises(ValueError, match="MD5"):
        copy_firmware(io.BytesIO(payload), target, "0" * 32)
    assert target.read_bytes() == b"previously verified image"
    assert not target.with_suffix(".partial").exists()


def test_download_rejects_invalid_digest_before_creating_output(tmp_path: Path) -> None:
    target = tmp_path / "image.bin"
    with pytest.raises(ValueError, match="MD5"):
        copy_firmware(io.BytesIO(b"image"), target, "../../image")
    assert list(tmp_path.iterdir()) == []


def test_download_size_limit_cleans_partial_output(tmp_path: Path) -> None:
    class OversizedStream:
        def read(self, size: int, /) -> bytes:
            return b"\x00" * size

    target = tmp_path / "image.bin"
    with pytest.raises(ValueError, match="size limit"):
        copy_firmware(OversizedStream(), target, "0" * 32)
    assert list(tmp_path.iterdir()) == []


def test_verified_image_is_reused_without_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = b"firmware already obtained from another region"
    target = tmp_path / "image.bin"
    target.write_bytes(payload)
    expected = hashlib.md5(payload, usedforsecurity=False).hexdigest()

    def unexpected_network(*args: object, **kwargs: object) -> None:
        raise AssertionError("A verified cached image should not be downloaded again")

    monkeypatch.setattr("devices.xiaomi.cloud.manage.urlopen", unexpected_network)
    image = obtain("https://example.com/image.bin", expected, target)
    assert image.sha256 == hashlib.sha256(payload).hexdigest()


def test_first_fetch_for_a_new_model_creates_its_ref_from_the_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = b"cached MCU image"
    digest = hashlib.md5(payload, usedforsecurity=False).hexdigest()
    saved = tmp_path / "metadata.json"
    saved.write_bytes(
        b'{"code":0,"result":{"version":"","url":"","mcu_version":"test7",'
        b'"mcu_safe_url":"https://example.com/mcu.bin","mcu_md5":"' + digest.encode() + b'"}}'
    )
    (tmp_path / "downloads").mkdir()
    (tmp_path / "downloads" / f"{digest}.bin").write_bytes(payload)
    ref = tmp_path / "devices/xiaomi/new_fan/ref"

    def unexpected_network(*args: object, **kwargs: object) -> None:
        raise AssertionError("A cached image should not be downloaded again")

    def saved_metadata(_model: str, _region: str) -> Path:
        return saved

    def new_ref(_model: str) -> Path:
        return ref

    monkeypatch.setattr(fetch_module, "metadata", saved_metadata)
    monkeypatch.setattr(fetch_module, "device_ref", new_ref)
    monkeypatch.setattr(fetch_module, "STATE", tmp_path)
    monkeypatch.setattr("devices.xiaomi.cloud.manage.urlopen", unexpected_network)
    fetch_module.fetch("de", "vendor.fan.new")
    assert (ref / f"vendor.fan.new_mcu_test7_{digest[:8]}.bin").read_bytes() == payload
    assert (ref / "firmware.json").is_file()


def test_mcu_only_metadata_survives_envelope_and_component_decoding() -> None:
    payload = (
        b'{"code":0,"result":{"version":"","url":"","mcu_version":"test7",'
        b'"mcu_safe_url":"https://example.com/mcu.bin","mcu_md5":"test-digest"}}'
    )
    response = msgspec.json.decode(payload, type=CloudResponse)
    info = msgspec.json.decode(response.result, type=FirmwareInfo)
    assert info.url == ""
    assert info.mcu_version == "test7"
    assert info.mcu_safe_url == "https://example.com/mcu.bin"
    assert info.mcu_md5 == "test-digest"


def test_session_writer_restricts_existing_file_permissions(tmp_path: Path) -> None:
    target = tmp_path / "session.json"
    target.write_text("previous")
    target.chmod(0o644)
    write_private(target, {"session": "test"})
    assert target.stat().st_mode & 0o777 == 0o600
    assert msgspec.json.decode(target.read_bytes(), type=dict[str, str]) == {"session": "test"}


@pytest.mark.parametrize(
    ("model", "name"),
    [
        ("xiaomi.fan.p45", "fan_p45"),
        ("dmaker.fan.p39", "dmaker_fan_p39"),
        ("lumi.sensor_magnet.aq2", "lumi_sensor_magnet_aq2"),
    ],
)
def test_model_names_its_device_directory(model: str, name: str) -> None:
    assert device_name(model) == name


@pytest.mark.parametrize(
    "model", ["xiaomi.fan", "../fan.p45", "xiaomi.fan.p45.x", "Xiaomi.fan.p45"]
)
def test_malformed_model_cannot_name_a_path(model: str) -> None:
    with pytest.raises(ValueError, match="Expected a Xiaomi model"):
        _ = device_name(model)
