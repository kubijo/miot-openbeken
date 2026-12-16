"""Probe anonymous firmware metadata access and download verified firmware images."""

import hashlib
import re
import sys
from http.client import HTTPResponse
from pathlib import Path
from typing import Literal, Protocol, cast
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

import msgspec
from rich.console import Console
from rich.table import Table
from tyro.extras import subcommand_cli_from_dict

_root = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(_root), str(_root / "tools")]
from common import write_json

from devices.xiaomi.cloud.models import device_ref

HERE = Path(__file__).resolve().parent
STATE = HERE / ".state"
CONSOLE = Console()
PATTERN = re.compile(
    r"/(?:home/(?:latest_version|checkversion)|v2/device/(?:latest_ver|batch_get_latest_ver|"
    r"multi_check_ota_ver_v2|check_device_version))|miio_fw|\"(?:app|mcu|wifi|firmware)_url\""
)


class CloudEnvelope(msgspec.Struct):
    code: int
    message: str = ""
    result: msgspec.Raw = msgspec.Raw(b"null")


class ProbeEvidence(msgspec.Struct):
    host: str
    endpoint: str
    model: str
    http_status: int
    response: CloudEnvelope


class VerifiedImage(msgspec.Struct):
    size: int
    sha256: str
    md5: str


class DownloadEvidence(msgspec.Struct):
    url: str
    image: VerifiedImage


class ByteStream(Protocol):
    def read(self, size: int, /) -> bytes: ...


def copy_firmware(source: ByteStream, target: Path, expected_md5: str) -> VerifiedImage:
    """Write only a bounded image whose digest matches its metadata."""
    if re.fullmatch(r"[0-9a-fA-F]{32}", expected_md5) is None:
        raise ValueError("Expected the 32 hexadecimal MD5 characters from firmware metadata")
    temporary = target.with_suffix(".partial")
    size = 0
    md5 = hashlib.md5(usedforsecurity=False)
    sha = hashlib.sha256()
    try:
        with temporary.open("wb") as output:
            while chunk := source.read(1024 * 1024):
                size += len(chunk)
                if size > 64 * 1024 * 1024:
                    raise ValueError("Firmware exceeds the download size limit")
                md5.update(chunk)
                sha.update(chunk)
                output.write(chunk)
        if size == 0 or md5.hexdigest() != expected_md5.lower():
            raise ValueError("Firmware is empty or its MD5 does not match the metadata")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return VerifiedImage(size, sha.hexdigest(), md5.hexdigest())


def obtain(url: str, md5: str, target: Path) -> VerifiedImage:
    """Reuse verified bytes or download the image without replacing valid data on failure."""
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Expected an HTTPS firmware URL without embedded credentials")
    if re.fullmatch(r"[0-9a-fA-F]{32}", md5) is None:
        raise ValueError("Expected the MD5 value from firmware metadata")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file():
        with target.open("rb") as source:
            actual = hashlib.file_digest(source, "md5").hexdigest()
        if actual == md5.lower() and target.stat().st_size > 0:
            return VerifiedImage(target.stat().st_size, sha256(target), actual)
    with cast(HTTPResponse, urlopen(url, timeout=30)) as response:
        return copy_firmware(response, target, md5)


def download(url: str, md5: str, model: str = "xiaomi.fan.p45") -> None:
    """Download a firmware URL from obtained metadata into the model's ref/, verifying its MD5."""
    if re.fullmatch(r"[0-9a-fA-F]{32}", md5) is None:
        raise ValueError("Expected the MD5 value from firmware metadata")
    target = device_ref(model) / f"{md5.lower()}.bin"
    image = obtain(url, md5, target)
    evidence = DownloadEvidence(urlsplit(url)._replace(query="", fragment="").geturl(), image)
    write_json(target.with_suffix(".json"), evidence)
    CONSOLE.print(f"[green]Verified[/green] {image.size:,} bytes → {target}")
    CONSOLE.print(f"SHA-256: {image.sha256}", style="dim")


def probe(
    region: Literal["cn", "de", "us", "sg", "ru", "in", "i2"] = "de",
    model: str = "xiaomi.fan.p45",
) -> None:
    """Test anonymous model-based metadata lookup and record the server's response."""
    host = "api.mijia.tech" if region == "cn" else f"{region}.api.io.mi.com"
    endpoint = "/home/latest_version"
    data = urlencode({"data": msgspec.json.encode({"model": model}).decode()}).encode()
    request = Request(f"https://{host}/app{endpoint}", data=data)
    try:
        with cast(HTTPResponse, urlopen(request, timeout=30)) as response:
            payload = response.read(1024 * 1024)
            http_status = response.status
    except HTTPError as error:
        with error:
            payload = error.read(1024 * 1024)
            http_status = error.code
    envelope = msgspec.json.decode(payload, type=CloudEnvelope)
    evidence = ProbeEvidence(host, endpoint, model, http_status, envelope)
    STATE.mkdir(parents=True, exist_ok=True)
    destination = STATE / f"anonymous-{region}.json"
    write_json(destination, evidence)
    status = "AUTH REQUIRED" if "auth" in envelope.message.lower() else "RESPONSE"
    table = Table("Host", "HTTP", "API code", "Result", box=None)
    table.add_row(host, str(evidence.http_status), str(envelope.code), status)
    CONSOLE.print(table)
    CONSOLE.print(f"Response evidence: {destination}", style="dim")


def sha256(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


if __name__ == "__main__":
    subcommand_cli_from_dict({"probe": probe, "download": download})
