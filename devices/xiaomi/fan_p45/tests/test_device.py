"""Check that the stock MCU image is only used when it matches the pinned SHA-256."""

import hashlib
from pathlib import Path

import pytest

from devices.xiaomi.fan_p45 import device

PAYLOAD = bytes(range(256)) * 4


def place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pinned_sha256: str) -> Path:
    image = tmp_path / "ref/mcu.bin"
    monkeypatch.setattr(device, "ROOT", tmp_path)
    monkeypatch.setattr(device, "IMAGE", image)
    monkeypatch.setattr(device, "IMAGE_SHA256", pinned_sha256)
    return image


def test_stock_image_returns_a_matching_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    image = place(tmp_path, monkeypatch, hashlib.sha256(PAYLOAD).hexdigest())
    image.parent.mkdir()
    _ = image.write_bytes(PAYLOAD)
    assert device.stock_image() == image


def test_missing_stock_image_names_the_cloud_fetch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ = place(tmp_path, monkeypatch, hashlib.sha256(PAYLOAD).hexdigest())
    with pytest.raises(FileNotFoundError, match="just dev::cloud fetch"):
        _ = device.stock_image()


def test_stock_image_rejects_bytes_that_miss_the_pinned_sha256(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    image = place(tmp_path, monkeypatch, "0" * 64)
    image.parent.mkdir()
    _ = image.write_bytes(PAYLOAD)
    with pytest.raises(ValueError, match="pinned SHA-256"):
        _ = device.stock_image()
