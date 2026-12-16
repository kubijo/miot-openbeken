"""Map Xiaomi cloud model identifiers to workspace paths."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PRIVATE = ROOT / "private/xiaomi"
MODEL = re.compile(r"(?P<vendor>[a-z0-9_]+)\.(?P<kind>[a-z0-9_]+)\.(?P<id>[a-z0-9_]+)")


def device_name(model: str) -> str:
    """Name a model's device directory, such as `fan_p45` for `xiaomi.fan.p45`.

    Other vendors keep their prefix: `dmaker_fan_p39`.
    Rejecting any other shape keeps the identifier safe in paths.
    """
    match = MODEL.fullmatch(model)
    if match is None:
        raise ValueError(f"Expected a Xiaomi model such as xiaomi.fan.p45, got {model!r}")
    vendor, kind, identifier = match.group("vendor", "kind", "id")
    return f"{kind}_{identifier}" if vendor == "xiaomi" else f"{vendor}_{kind}_{identifier}"


def device_ref(model: str) -> Path:
    return ROOT / "devices/xiaomi" / device_name(model) / "ref"


def metadata(model: str, region: str) -> Path:
    """Return where a model's authenticated metadata response for one region is saved."""
    return PRIVATE / f"firmware-{device_name(model)}-{region}.json"
