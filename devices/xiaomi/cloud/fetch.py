"""Fetch the firmware images described by an authenticated metadata response."""

import sys
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import msgspec
import tyro
from rich.console import Console

_root = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(_root), str(_root / "tools")]
from common import write_json

from devices.xiaomi.cloud.api import CloudResponse, FirmwareInfo
from devices.xiaomi.cloud.manage import STATE, copy_firmware, obtain
from devices.xiaomi.cloud.models import device_ref, metadata


class FirmwareImage(msgspec.Struct):
    file: str
    model: str
    component: Literal["module", "mcu"]
    version: str
    size: int
    md5: str
    sha256: str
    source: str
    regions: list[str]


class Catalog(msgspec.Struct):
    images: list[FirmwareImage] = msgspec.field(default_factory=list)


def fetch(region: str = "de", model: str = "xiaomi.fan.p45") -> None:
    """Download each image with a URL and digest in a model's saved metadata into its ref/."""
    if region not in ("cn", "de", "us", "sg", "ru", "in", "i2"):
        raise ValueError("Unknown Xiaomi region")
    response = msgspec.json.decode(metadata(model, region).read_bytes(), type=CloudResponse)
    if response.code != 0:
        raise ValueError(f"Firmware query failed with code {response.code}")
    info = msgspec.json.decode(response.result, type=FirmwareInfo)
    ref = device_ref(model)
    ref.mkdir(parents=True, exist_ok=True)
    manifest = ref / "firmware.json"
    catalog = (
        msgspec.json.decode(manifest.read_bytes(), type=Catalog)
        if manifest.is_file()
        else Catalog()
    )
    offers: tuple[tuple[Literal["module", "mcu"], str, str, str], ...] = (
        ("module", info.version, info.safe_url or info.url, info.md5),
        ("mcu", info.mcu_version, info.mcu_safe_url, info.mcu_md5),
    )
    for label, version, url, digest in offers:
        if url and digest:
            if not version.isalnum():
                raise ValueError("Unexpected firmware version")
            target = ref / f"{model}_{label}_{version}_{digest[:8]}.bin"
            previous = next((image for image in catalog.images if image.md5 == digest), None)
            if previous is not None:
                target = ref / previous.file
            cached = STATE / "downloads" / f"{digest}.bin"
            if not target.exists() and cached.is_file():
                # Recheck the earlier download through the same integrity boundary.
                with cached.open("rb") as source:
                    _ = copy_firmware(source, target, digest)
            image = obtain(url, digest, target)
            if previous is None:
                catalog.images.append(
                    FirmwareImage(
                        target.name,
                        model,
                        label,
                        version,
                        image.size,
                        image.md5,
                        image.sha256,
                        urlsplit(url)._replace(query="", fragment="").geturl(),
                        [region],
                    )
                )
            elif region not in previous.regions:
                previous.regions = sorted([*previous.regions, region])
            write_json(manifest, catalog)
            Console().print(f"Verified {label} {version}: {image.size:,} bytes → {target.name}")


if __name__ == "__main__":
    tyro.cli(fetch)
