"""Check the actual BL602 flash-vars implementation at a controlled EasyFlash boundary."""

import fcntl
import hashlib
import resource
import sys
import tempfile
from pathlib import Path

import msgspec
import tyro

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import CONSOLE, ROOT, CompileCommand, compilation_database, run, show_path, write_json

HERE = Path(__file__).resolve().parent
SOURCE = ROOT / "repos/OpenBK7231T_App/src"
STATE = HERE / ".state/flash-vars"
SDK = HERE / ".state/workspace/sdk/OpenBL602/components/stage/easyflash4/inc"
SCENARIOS = (
    ("empty", "empty"),
    ("reload-empty", "empty"),
    ("seeded", "seeded"),
    ("reload-seeded", "seeded"),
    ("after-complete", "seeded"),
    ("preloaded", "preloaded"),
)


class Evidence(msgspec.Struct):
    boundary: str
    input_sha256: dict[str, str]
    binary_sha256: dict[str, str]
    passed: list[str]


def inputs() -> dict[str, str]:
    """Include the production HAL, real declarations, harness, and build environment."""
    paths = [
        Path(__file__),
        HERE / "flash_vars.c",
        SOURCE / "hal/bl602/hal_flashVars_bl602.c",
        SOURCE / "hal/hal_flashVars.h",
        SOURCE / "new_common.h",
        SOURCE / "obk_config.h",
        SOURCE / "logging/logging.h",
        *(SDK / name for name in ("easyflash.h", "ef_cfg.h", "ef_def.h")),
        ROOT / "tools/common.py",
        ROOT / ".clangd",
        ROOT / "flake.lock",
    ]
    return {
        str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths
    }


def check() -> None:
    """Compile and run independent processes against file-backed EasyFlash blobs."""
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "run.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _check()


def _check() -> None:
    evidence = STATE / "evidence.json"
    evidence.unlink(missing_ok=True)
    if not (SDK / "easyflash.h").is_file():
        raise RuntimeError("OpenBeken SDK is missing; run the openbeken setup recipe first")
    before = inputs()
    flags = [
        "gcc",
        "-std=gnu99",
        "-g",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-DWINDOWS=1",
        "-DLINUX=1",
        "-DPLATFORM_BL602=1",
        "-I" + str(SOURCE),
        "-I" + str(SOURCE / "win32/stubs"),
        "-I" + str(SDK),
    ]
    helper = HERE / "flash_vars.c"
    database = STATE / "compile_commands.json"
    write_json(database, [CompileCommand(str(STATE), str(helper), [*flags, "-c", str(helper)])])
    compilation_database(database, STATE / "ide/compile_commands.json", [])
    passed: list[str] = []
    binaries: dict[str, str] = {}
    # Failed assertions are reported in the log without leaving core dumps in the workspace.
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    CONSOLE.print("[bold]BL602 boot-counter and retained-data checks[/bold]\n")
    for mode in ("normal", "sanitized"):
        binary = STATE / f"flash-vars-{mode}"
        run(
            [
                *flags,
                *(
                    ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"]
                    if mode == "sanitized"
                    else []
                ),
                helper,
                SOURCE / "hal/bl602/hal_flashVars_bl602.c",
                "-o",
                binary,
            ],
            cwd=STATE,
            log=STATE / f"build-{mode}.log",
            label=f"Build actual BL602 HAL ({mode})",
        )
        binaries[mode] = hashlib.sha256(binary.read_bytes()).hexdigest()
        with tempfile.TemporaryDirectory(prefix=f"{mode}-", dir=STATE) as directory:
            # GCC 13's ASan died with nested SEGVs in 10 of 40 runs under Linux 7.0's ASLR,
            # and in none of 40 without it.
            launcher = ["setarch", "-R"] if mode == "sanitized" else []
            for scenario, store in SCENARIOS:
                run(
                    [*launcher, binary, scenario, Path(directory) / f"{store}.bin"],
                    cwd=Path(directory),
                    log=STATE / f"{mode}-{scenario}.log",
                    label=f"{scenario} ({mode})",
                )
                passed.append(f"{mode}/{scenario}")
    if before != inputs():
        raise RuntimeError("Flash-vars test inputs changed during verification")
    write_json(
        evidence,
        Evidence("BL602 HAL, native ABI, file-backed EasyFlash API", before, binaries, passed),
    )
    CONSOLE.print(
        "\n[bold green]PASS[/bold green] Counters, retained data, and fresh-process reload"
    )
    show_path("Evidence", evidence)


if __name__ == "__main__":
    tyro.cli(check)
