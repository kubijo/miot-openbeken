"""A Nix browser from another driver revision must never be selected silently."""

from pathlib import Path

import pytest

from devices.xiaomi.fan_p45.playwright.runtime import chromium_binary


def test_browser_requires_the_clients_revision(tmp_path: Path) -> None:
    other = tmp_path / "chromium-100/chrome-linux64/chrome"
    other.parent.mkdir(parents=True)
    other.touch()
    manifest = b'{"browsers":[{"name":"chromium","revision":"101"}]}'
    with pytest.raises(RuntimeError, match="do not match"):
        chromium_binary(tmp_path, manifest)
    expected = tmp_path / "chromium-101/chrome-linux64/chrome"
    expected.parent.mkdir(parents=True)
    expected.touch()
    assert chromium_binary(tmp_path, manifest) == expected


@pytest.mark.parametrize("revision", ["../100", "", "-1"])
def test_browser_rejects_invalid_revisions(tmp_path: Path, revision: str) -> None:
    manifest = ('{"browsers":[{"name":"chromium","revision":"' + revision + '"}]}').encode()
    with pytest.raises(ValueError, match="numeric Chromium revision"):
        chromium_binary(tmp_path, manifest)
