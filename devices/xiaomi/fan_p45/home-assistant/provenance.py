"""Freeze executable, firmware and bridge inputs before starting a lab."""

import hashlib
from pathlib import Path

import msgspec
from common import ROOT, write_json
from openbeken.manage import STATE as BUILD_STATE
from openbeken.manage import PeerBuild, peer_tools_digest, source_digest

from devices.xiaomi.fan_p45.device import PRESET, stock_image

HERE = Path(__file__).resolve().parent
DEVICE = HERE.parent
BINARY = BUILD_STATE / "host-normal/miot-peer"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def input_paths() -> list[Path]:
    return sorted(
        {
            *HERE.glob("*.py"),
            *HERE.glob("*.robot"),
            *HERE.glob("*.yaml"),
            *(DEVICE / "playwright").glob("*.py"),
            HERE / "mosquitto.conf",
            DEVICE / "device.py",
            DEVICE / "renode/p45.resource",
            DEVICE / "renode/p45.repl",
            DEVICE / "renode/P45Controller.cs",
            DEVICE / "renode/properties.py",
            DEVICE / "renode/stimulus.py",
            DEVICE / "renode/mcu.py",
            ROOT / "platforms/ht32/renode/HT32.cs",
            ROOT / "tools/renode/peer.py",
            ROOT / "tools/renode/trace.py",
            ROOT / "tools/renode/package.nix",
            ROOT / "tools/openbeken/network.py",
            ROOT / "tools/common.py",
            ROOT / "config/renode.ini",
            ROOT / "config/development.nix",
            ROOT / "uv.lock",
            ROOT / "flake.lock",
            PRESET,
            stock_image(),
        }
    )


class Manifest(msgspec.Struct):
    source_sha256: str
    binary_sha256: str
    harness_sha256: str
    inputs_sha256: dict[str, str]

    def verify(self, directory: Path, *, mounted: bool = True) -> None:
        actual = {str(path.relative_to(ROOT)): digest(path) for path in input_paths()}
        if (
            actual != self.inputs_sha256
            or source_digest() != self.source_sha256
            or digest(BINARY) != self.binary_sha256
            or peer_tools_digest() != self.harness_sha256
        ):
            raise ValueError("Lab inputs changed; rerun with a fresh snapshot")
        for name, expected in self.inputs_sha256.items():
            if digest(directory / "inputs" / name) != expected:
                raise ValueError(f"Lab snapshot changed: {name}")
        if digest(directory / "inputs/miot-peer") != self.binary_sha256:
            raise ValueError("Lab executable snapshot changed")
        if (
            mounted
            and digest(directory / "ha/configuration.yaml")
            != self.inputs_sha256[str((HERE / "configuration.yaml").relative_to(ROOT))]
        ):
            raise ValueError("Mounted Home Assistant configuration differs from its snapshot")


def load_manifest(directory: Path) -> Manifest:
    return msgspec.json.decode((directory / "manifest.json").read_bytes(), type=Manifest)


def freeze(directory: Path) -> Manifest:
    receipt = msgspec.json.decode(BINARY.with_name("peer-build.json").read_bytes(), type=PeerBuild)
    if (
        receipt.source_sha256 != source_digest()
        or receipt.binary_sha256 != digest(BINARY)
        or receipt.harness_sha256 != peer_tools_digest()
    ):
        raise ValueError("Host binary does not match its source and harness receipt")
    files = {str(path.relative_to(ROOT)): path.read_bytes() for path in input_paths()}
    manifest = Manifest(
        receipt.source_sha256,
        receipt.binary_sha256,
        receipt.harness_sha256,
        {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
    )
    files["miot-peer"] = BINARY.read_bytes()
    for name, data in files.items():
        path = directory / "inputs" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_bytes(data)
        temporary.chmod(0o555 if name == "miot-peer" else 0o444)
        temporary.replace(path)
    write_json(directory / "manifest.json", manifest)
    manifest.verify(directory, mounted=False)
    return manifest
