"""Check that reference documents are only kept when they match their pinned SHA-256."""

import hashlib
import io
from pathlib import Path

import msgspec
import pytest

from tools import references

PAYLOAD = b"reference document" * 64
URL = "https://example.org/document.pdf"


def scope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry: dict[str, str]) -> list[str]:
    ref = tmp_path / "platforms/chip/ref"
    ref.mkdir(parents=True)
    _ = (ref / "sources.json").write_bytes(msgspec.json.encode([entry]))
    requests: list[str] = []

    def fake_urlopen(url: str, **_kwargs: object) -> io.BytesIO:
        requests.append(url)
        return io.BytesIO(PAYLOAD)

    monkeypatch.setattr(references, "ROOT", tmp_path)
    monkeypatch.setattr(references, "urlopen", fake_urlopen)
    return requests


def entry(
    sha256: str = hashlib.sha256(PAYLOAD).hexdigest(), file: str = "document.pdf"
) -> dict[str, str]:
    return {"file": file, "url": URL, "sha256": sha256}


def test_fetch_downloads_once_and_reuses_the_verified_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    requests = scope(tmp_path, monkeypatch, entry())
    references.fetch()
    references.fetch()
    assert (tmp_path / "platforms/chip/ref/document.pdf").read_bytes() == PAYLOAD
    assert requests == [URL]


def test_changed_source_leaves_no_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _ = scope(tmp_path, monkeypatch, entry(sha256="0" * 64))
    with pytest.raises(ValueError, match="source has changed"):
        references.fetch()
    assert list((tmp_path / "platforms/chip/ref").iterdir()) == [
        tmp_path / "platforms/chip/ref/sources.json"
    ]


def test_existing_mismatched_copy_is_reported_not_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    requests = scope(tmp_path, monkeypatch, entry())
    local = tmp_path / "platforms/chip/ref/document.pdf"
    _ = local.write_bytes(b"edited")
    with pytest.raises(ValueError, match="remove it to fetch it again"):
        references.fetch()
    assert local.read_bytes() == b"edited"
    assert requests == []


def test_file_names_cannot_leave_their_ref_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ = scope(tmp_path, monkeypatch, entry(file="../escape.pdf"))
    with pytest.raises(ValueError, match="plain file name"):
        references.fetch()
