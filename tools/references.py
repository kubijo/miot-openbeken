"""Fetch the public reference documents each scope's `ref/sources.json` lists, verified by SHA-256."""

import hashlib
from http.client import HTTPResponse
from pathlib import Path
from typing import cast
from urllib.parse import urlsplit
from urllib.request import urlopen

import msgspec
import tyro
from common import CONSOLE, ROOT

SCOPES = ("devices", "platforms", "tools")
MAX_BYTES = 64 * 1024 * 1024


class Source(msgspec.Struct, forbid_unknown_fields=True):
    file: str
    url: str
    sha256: str


def manifests() -> list[Path]:
    return sorted(
        path
        for scope in SCOPES
        for path in (ROOT / scope).glob("**/ref/sources.json")
        if ".state" not in path.parts
    )


def load(manifest: Path) -> list[Source]:
    sources = msgspec.json.decode(manifest.read_bytes(), type=list[Source])
    for source in sources:
        if Path(source.file).name != source.file:
            raise ValueError(f"{manifest}: {source.file!r} must be a plain file name")
        if urlsplit(source.url).scheme != "https":
            raise ValueError(f"{manifest}: {source.url} must use HTTPS")
    return sources


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download(source: Source, target: Path) -> None:
    """Write target only once the whole download matches the pinned SHA-256."""
    partial = target.with_name(f"{target.name}.partial")
    digest = hashlib.sha256()
    size = 0
    try:
        with (
            cast(HTTPResponse, urlopen(source.url, timeout=30)) as response,
            partial.open("wb") as output,
        ):
            while chunk := response.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ValueError(f"{source.url} exceeds {MAX_BYTES:,} bytes")
                digest.update(chunk)
                output.write(chunk)
        if digest.hexdigest() != source.sha256:
            raise ValueError(
                f"{source.url} no longer matches its pinned SHA-256; the source has changed"
            )
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)


def fetch() -> None:
    """Download missing reference documents and check every one against its pinned SHA-256."""
    for manifest in manifests():
        for source in load(manifest):
            target = manifest.parent / source.file
            name = target.relative_to(ROOT)
            if not target.is_file():
                download(source, target)
                CONSOLE.print(f"Fetched {name}")
            elif sha256(target) != source.sha256:
                raise ValueError(
                    f"{name} does not match its pinned SHA-256; remove it to fetch it again"
                )


if __name__ == "__main__":
    tyro.cli(fetch)
