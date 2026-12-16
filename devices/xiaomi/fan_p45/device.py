"""Identify the Xiaomi Smart Tower Fan 2 (`xiaomi.fan.p45`) inputs shared by its harnesses."""

import hashlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]

MODEL = "xiaomi.fan.p45"
# The verified stock MCU application; its vector table sits at LOAD_ADDRESS, above the bootloader.
IMAGE = HERE / "ref/xiaomi.fan.p45_mcu_0007_b42a82d8.bin"
IMAGE_SHA256 = "05db1997a148df2dc9f66ef7c3ff646095c7336f27c1b93844154d805f30d0bd"
LOAD_ADDRESS = 0xC00
FETCH_IMAGE = (
    "Fetch it with a Xiaomi account: run "
    + "`just dev::cloud api login`, `just dev::cloud api lookup`, then `just dev::cloud fetch`."
)
# The contribution's startup preset, and what the flashed image appends to it.
PRESET = ROOT / "repos/OpenBK7231T_App/docs/autoexecs/Xiaomi-Smart-Tower-Fan-2-p45.bat"
STARTUP = HERE / "startup.bat"


def stock_image() -> Path:
    """Return IMAGE once it matches the pinned SHA-256.

    Xiaomi's CDN only serves it through a signed link, so it is fetched with a Xiaomi login rather than downloaded here.
    """
    if not IMAGE.is_file():
        raise FileNotFoundError(f"{IMAGE.relative_to(ROOT)} is missing. {FETCH_IMAGE}")
    with IMAGE.open("rb") as image:
        if hashlib.file_digest(image, "sha256").hexdigest() != IMAGE_SHA256:
            raise ValueError(f"{IMAGE.relative_to(ROOT)} does not match the pinned SHA-256")
    return IMAGE
