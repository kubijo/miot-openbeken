"""Build and test OpenBeken without writing into its contribution checkout."""

import fcntl
import hashlib
import os
import re
import shlex
import shutil
import sys
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Literal

import msgspec
import tyro

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import (
    CONSOLE,
    ROOT,
    CompileCommand,
    compilation_database,
    firmware,
    flake_packages,
    jobs,
    output,
    run,
    write_json,
)
from openbeken import msvc
from renode.filesystem import seed

SOURCE = ROOT / "repos/OpenBK7231T_App"
STATE = Path(__file__).resolve().parent / ".state"
WORK = STATE / "workspace"
# The SDK's GigaDevice variant differs from the emulator's
# Winbond image only in boot header flash parameters.
SDK_IMAGE = (
    WORK
    / "sdk/OpenBL602/customer_app/bl602_sharedApp/build_out/whole_dts40M_pt2M_boot2release_c84015.bin"
)
# Upstream publishes this Winbond-variant OTA for every
# BL602 module; OTA leaves the boot header alone.
SDK_OTA = (
    WORK
    / "sdk/OpenBL602/customer_app/bl602_sharedApp/build_out/ota/dts40M_pt2M_boot2release_ef4015/FW_OTA.bin.xz.ota"
)
# Images fill 4 MiB of flash, such as the GigaDevice part reporting flash ID C84016.
FLASH_SIZE = 0x400000
type HostMode = Literal["normal", "asan", "ubsan"]
# Upstream sources warn too much for a global -Werror;
# these are the contribution's own.
WARNING_FREE = ("src/driver/drv_miot.c", "src/driver/drv_miot.h", "src/selftest/selftest_miot.c")
type Context = Literal["host", "bl602"]


class BuildIdentity(msgspec.Struct, frozen=True):
    version: str
    source_date_epoch: str


class PeerBuild(msgspec.Struct):
    source_sha256: str
    binary_sha256: str
    harness_sha256: str


class GitEntry(msgspec.Struct):
    mode: str
    revision: str
    name: str


@contextmanager
def workspace_lock() -> Generator[None]:
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / "build.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("Another OpenBeken build or setup is running") from error
        yield


def git_entries(root: Path) -> list[GitEntry]:
    entries: list[GitEntry] = []
    for record in output(["git", "ls-files", "--stage", "-z"], cwd=root).split("\0"):
        if not record:
            continue
        metadata, name = record.split("\t", 1)
        mode, revision, stage = metadata.split()
        if stage != "0":
            raise ValueError(f"Unmerged build input: {name}")
        entries.append(GitEntry(mode, revision, name))
    return entries


def host_dependencies(root: Path) -> dict[str, str]:
    """Use the editable checkout's dependency HEAD when initialized, else its gitlink."""
    dependencies: dict[str, str] = {}
    for entry in git_entries(root):
        if entry.mode != "160000" or not entry.name.startswith("libraries/"):
            continue
        path = root / entry.name
        revision = entry.revision
        if (path / ".git").exists():
            if output(["git", "status", "--porcelain", "--untracked-files=all"], cwd=path):
                raise ValueError(f"Dependency has local changes: {path}")
            revision = output(["git", "rev-parse", "HEAD"], cwd=path)
        dependencies[entry.name] = revision
    return dependencies


def sync_host_dependencies() -> None:
    for name, revision in host_dependencies(SOURCE).items():
        # Only the disposable build checkout's index changes. make berry uses it
        # for its own submodule update, including local dependency revisions.
        run(["git", "update-index", "--cacheinfo", f"160000,{revision},{name}"], cwd=WORK)
        path = WORK / name
        configuration: list[str | Path] = []
        if (SOURCE / name / ".git").exists():
            records = output(
                [
                    "git",
                    "config",
                    "-f",
                    ".gitmodules",
                    "-z",
                    "--get-regexp",
                    r"^submodule\..*\.path$",
                ],
                cwd=SOURCE,
            )
            key = next(
                record.split("\n", 1)[0].removesuffix(".path") + ".url"
                for record in records.split("\0")
                if record and record.split("\n", 1)[1] == name
            )
            configuration = ["-c", "protocol.file.allow=always", "-c", f"{key}={SOURCE / name}"]
            if (path / ".git").exists():
                run(["git", "fetch", SOURCE / name, revision], cwd=path)
        run(
            [
                "git",
                *configuration,
                "submodule",
                "update",
                "--init",
                "--recursive",
                "--checkout",
                "--",
                name,
            ],
            cwd=WORK,
        )
        if output(["git", "rev-parse", "HEAD"], cwd=path) != revision:
            raise RuntimeError(f"Dependency revision mismatch: {name}")


def peer_tools_digest() -> str:
    inputs = [
        Path(__file__),
        Path(__file__).with_name("peer.c"),
        Path(__file__).with_name("host_compat.h"),
        ROOT / "flake.lock",
    ]
    return hashlib.sha256(b"\0".join(path.read_bytes() for path in inputs)).hexdigest()


def source_digest(root: Path | None = None) -> str:
    """Include local contribution edits, including new files, in build provenance."""
    root = SOURCE if root is None else root
    names = output(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=root
    )
    dependencies = host_dependencies(root)
    digest = hashlib.sha256()
    for name in sorted(set(names.split("\0")) - {""}):
        if not name.startswith(("src/", "include/", "libraries/")) and name not in {
            "custom.mk",
            "Makefile",
            ".gitmodules",
        }:
            continue
        path = root / name
        if name in dependencies:
            digest.update(name.encode() + b"\0gitlink\0" + dependencies[name].encode() + b"\0")
        elif path.is_file():
            digest.update(name.encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def build_identity() -> BuildIdentity:
    """Name firmware after its source alone, so rebuilding the same source gives the same image.

    GCC stamps SOURCE_DATE_EPOCH into `__DATE__` and `__TIME__`;
    builds pass the last commit's time in place of the dev shell's 1980 default.
    """
    version = output(["git", "describe", "--tags", "--always"], cwd=SOURCE)
    if output(["git", "status", "--porcelain", "--ignore-submodules=dirty"], cwd=SOURCE):
        version += f"-dirty.{source_digest()[:8]}"
    return BuildIdentity(version, output(["git", "log", "-1", "--format=%ct"], cwd=SOURCE))


@contextmanager
def stamped(build: Path, identity: BuildIdentity, sdk: Path) -> Generator[None]:
    """Recompile the sources that embed the version or build time whenever either changes.

    Make tracks neither, so a changed identity alone would leave their objects stale.
    The SDK prints its own build time at boot, so its sources are scanned too.
    """
    stamp = build / "identity.json"
    if (
        not stamp.exists()
        or msgspec.json.decode(stamp.read_bytes(), type=BuildIdentity) != identity
    ):
        stamp.unlink(missing_ok=True)
        for path in [*(WORK / "src").rglob("*"), *sdk.rglob("*")]:
            if (
                path.suffix in {".c", ".cpp"}
                and path.is_file()
                and re.search(rb"USER_SW_VER|__DATE__|__TIME__", path.read_bytes())
            ):
                path.touch()
    yield
    write_json(stamp, identity)


@contextmanager
def content_tracked(build: Path) -> Generator[None]:
    """Recompile sources whose content changed since the last build, whatever their timestamps.

    The rsync in snapshot() keeps the checkout's timestamps, so a file restored after a variant build,
    such as one with a commit reverted, can look older than the objects built from the variant.
    """
    manifest = build / "sources.json"
    previous = (
        msgspec.json.decode(manifest.read_bytes(), type=dict[str, str]) if manifest.exists() else {}
    )
    current = {
        str(path.relative_to(WORK)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in (WORK / "src").rglob("*")
        if path.is_file()
    }
    for name, digest in current.items():
        if previous.get(name) != digest:
            (WORK / name).touch()
    manifest.unlink(missing_ok=True)
    yield
    write_json(manifest, current)


def snapshot() -> str:
    STATE.mkdir(parents=True, exist_ok=True)
    if not (WORK / ".git").exists():
        run(["git", "clone", "--shared", SOURCE, WORK])
    else:
        run(["git", "remote", "set-url", "origin", SOURCE], cwd=WORK)
    revision = output(["git", "rev-parse", "HEAD"], cwd=SOURCE)
    run(["git", "reset", "--hard", revision], cwd=WORK)
    exclusions = [".git", "sdk", "libraries/berry", "output", "build", "configMemory.bin"]
    run(
        [
            "rsync",
            "-a",
            "--delete",
            *[f"--exclude=/{item}" for item in exclusions],
            str(SOURCE) + "/",
            str(WORK) + "/",
        ]
    )
    # Upstream copies each build into output/<APP_VERSION>/, a new directory for every dirty source;
    # images are read from the SDK build tree instead.
    shutil.rmtree(WORK / "output", ignore_errors=True)
    return revision


def setup() -> None:
    with workspace_lock():
        _setup()


def _setup() -> None:
    snapshot()
    run(
        [
            "git",
            "submodule",
            "update",
            "--init",
            "--recursive",
            "--depth=1",
            "libraries/berry",
            "sdk/OpenBL602",
        ],
        cwd=WORK,
    )
    run(["make", "berry"], cwd=WORK)


def source_database(mode: Context, destination: Path) -> None:
    """Write a build's compilation database with the contribution checkout's paths."""
    context = "host-normal" if mode == "host" else "bl602"
    database = STATE / context / "compile_commands.json"
    if not database.exists():
        raise RuntimeError(f"Build {mode} first, e.g. with `just dev::setup`; missing {database}")
    compilation_database(
        database,
        destination / "compile_commands.json",
        [(WORK, SOURCE)],
        compiler_paths=[WORK / "sdk/OpenBL602/toolchain/riscv/Linux/bin"],
    )


def select_context(mode: Annotated[Context, tyro.conf.Positional]) -> None:
    source_database(mode, STATE / "ide")
    (STATE / "ide/target").write_text(mode + "\n")


def contribution_warnings(build_log: str) -> list[str]:
    return [
        line
        for line in build_log.splitlines()
        if ": warning: " in line and os.path.normpath(line.split(":", 1)[0]) in WARNING_FREE
    ]


def build_host(mode: Annotated[HostMode, tyro.conf.Positional] = "normal") -> None:
    with workspace_lock():
        _build_host(mode)


def _build_host(mode: HostMode) -> None:
    snapshot()
    sync_host_dependencies()
    run(["make", "berry"], cwd=WORK)
    if source_digest(WORK) != source_digest():
        raise RuntimeError("Host build workspace does not match the contribution checkout")
    build = STATE / f"host-{mode}"
    build.mkdir(parents=True, exist_ok=True)
    command = ["make", "-f", "custom.mk", f"-j{jobs()}", "-B", f"BUILD_DIR={build}"]
    if mode != "normal":
        command.append(f"{mode.upper()}=1")
    log = STATE / f"logs/build-host-{mode}.log"
    run(
        ["bear", "--output", build / "compile_commands.json", "--", *command],
        cwd=WORK,
        env={
            "CFLAGS": "-std=gnu99 -W -Wall -Wextra -g -Wno-error=format-security "
            f"-include {Path(__file__).parent / 'host_compat.h'}",
        },
        log=log,
    )
    if warnings := contribution_warnings(log.read_text(errors="replace")):
        raise RuntimeError("Contribution sources compiled with warnings:\n" + "\n".join(warnings))
    if mode == "normal":
        select_context("host")


def build_msvc() -> None:
    """Compile and link the MSVC project as upstream's Windows CI does, with clang-cl and lld-link."""
    with workspace_lock():
        snapshot()
        sync_host_dependencies()
        run(["make", "berry"], cwd=WORK)
        if source_digest(WORK) != source_digest():
            raise RuntimeError("MSVC build workspace does not match the contribution checkout")
        msvc.build(WORK, STATE)


def build_bl602_alt() -> None:
    """Build upstream's BL602_ALT firmware, the BL602 port on bouffalo_sdk, with its default drivers."""
    with workspace_lock():
        snapshot()
        sync_host_dependencies()
        run(["make", "berry"], cwd=WORK)
        if source_digest(WORK) != source_digest():
            raise RuntimeError("BL602_ALT build workspace does not match the contribution checkout")
        pinned = output(["nix", "eval", "--raw", f"{ROOT}#bouffalo-sdk.rev"])
        gitlink = next(
            entry.revision for entry in git_entries(SOURCE) if entry.name == "sdk/bouffalo_sdk"
        )
        if gitlink != pinned:
            raise RuntimeError(f"sdk/bouffalo_sdk points at {gitlink}, but the flake pins {pinned}")
        sdk, toolchain = flake_packages("bouffalo-sdk", "xuantie-toolchain")
        identity = build_identity()
        # The port's CMakeLists.txt includes $BL_SDK_BASE/../../platforms/obk_main.cmake,
        # so the SDK must sit at its submodule path rather than in the Nix store.
        run(
            [
                "rsync",
                "-a",
                "--delete",
                "--chmod=u+w",
                f"{sdk}/",
                f"{WORK / 'sdk/bouffalo_sdk'}/",
            ]
        )
        with stamped(STATE / "bl602-alt", identity, WORK / "sdk/bouffalo_sdk"):
            run(
                firmware(
                    [
                        "make",
                        "-C",
                        WORK / "platforms/BL602_ALT",
                        "CHIP=bl602",
                        "BOARD=bl602dk",
                        f"APP_VERSION={identity.version}",
                        "OBK_VARIANT=0",
                    ]
                ),
                cwd=WORK,
                env={
                    "PATH": f"{toolchain}/bin:{os.environ['PATH']}",
                    "SOURCE_DATE_EPOCH": identity.source_date_epoch,
                },
                log=STATE / "logs/build-bl602-alt.log",
                label="BL602_ALT firmware",
                timeout=3600,
            )


def test_msvc() -> None:
    """Build the MSVC project, then run its selftests under Wine."""
    build_msvc()
    msvc.test(STATE)


def test_host(mode: Annotated[HostMode, tyro.conf.Positional] = "normal") -> None:
    with workspace_lock():
        _test_host(mode)


def _test_host(mode: HostMode) -> None:
    _build_host(mode)
    build = STATE / f"host-{mode}"
    env: dict[str, str] = {}
    if mode == "asan":
        env["LSAN_OPTIONS"] = f"suppressions={SOURCE}/platforms/linux/asan.suppressions"
    elif mode == "ubsan":
        suppressions = build / "ubsan.suppressions"
        upstream = (SOURCE / "platforms/linux/ubsan.suppressions").read_text()
        ours = (Path(__file__).resolve().parent / "ubsan.suppressions").read_text()
        suppressions.write_text(upstream.rstrip("\n") + "\n" + ours)
        env["UBSAN_OPTIONS"] = f"halt_on_error=1:print_stacktrace=1:suppressions={suppressions}"
    run(
        [build / "win_main", "-runUnitTests", "2"],
        cwd=build,
        env=env,
        log=STATE / f"logs/test-host-{mode}.log",
    )
    # The contention check binds miotFan to coalesce speeds; trees from before the fan binding skip it.
    driver = WORK / "src/driver/drv_miot.c"
    if driver.exists() and '"miotFan"' in driver.read_text():
        _test_queue(mode, env)
    else:
        CONSOLE.print("No MIoT fan binding in this tree; skipping its queue contention check.")


def _test_queue(mode: HostMode, env: dict[str, str]) -> None:
    """Exercise contention against the host objects just built by test-host."""
    build = STATE / f"host-{mode}"
    commands = msgspec.json.decode(
        (build / "compile_commands.json").read_bytes(), type=list[CompileCommand]
    )
    entry = next(item for item in commands if Path(item.file).name == "win_main.c")
    if entry.arguments is None:
        raise ValueError("Bear must provide compiler argument arrays")
    source_index = entry.arguments.index(entry.file)
    output_index = entry.arguments.index("-o") + 1

    def compile_response(arguments: Sequence[str | Path], name: str) -> None:
        response = build / f"{name}.rsp"
        response.write_text(shlex.join(str(arg) for arg in arguments[1:]) + "\n")
        run(
            [arguments[0], "@" + str(response)],
            cwd=Path(entry.directory),
            log=STATE / f"logs/{name}-{mode}.log",
            timeout=30,
        )

    args = list(entry.arguments)
    args[output_index] = str(build / "queue_main.o")
    args.insert(source_index, "-Dmain=OBK_HostMain")
    compile_response(args, "build-queue-main")
    args = list(entry.arguments)
    source = Path(__file__).parent / "queue_check.c"
    args[source_index] = str(source)
    args[output_index] = str(build / "queue_check.o")
    args.insert(source_index, "-Werror")
    compile_response(args, "build-queue-check")
    raw_database = build / "queue-compile_commands.json"
    write_json(raw_database, [CompileCommand(entry.directory, str(source), args)])
    compilation_database(raw_database, STATE / "queue-ide/compile_commands.json", [(WORK, SOURCE)])
    compile_response(
        [
            args[0],
            *object_paths(commands),
            build / "queue_main.o",
            build / "queue_check.o",
            *[
                f"-Wl,--wrap={name}"
                for name in (
                    "xSemaphoreCreateMutex",
                    "xSemaphoreTake",
                    "xSemaphoreGive",
                    "HTTPServer_Start",
                    "HTTPServer_RunQuickTick",
                )
            ],
            "-o",
            build / "queue-check",
            *(
                [f"-fsanitize={'address' if mode == 'asan' else 'undefined'}"]
                if mode != "normal"
                else []
            ),
            "-lpthread",
            "-lm",
            "-lnsl",
        ],
        "link-queue-check",
    )
    run(
        [build / "queue-check"],
        cwd=build,
        env=env,
        log=STATE / f"logs/test-queue-{mode}.log",
        label="MIoT queue contention and restart",
        timeout=10,
    )


def build_peer(mode: Annotated[HostMode, tyro.conf.Positional] = "normal") -> None:
    """Link the UART test peer against the complete host build."""
    with workspace_lock():
        _build_peer(mode)


def object_paths(commands: Sequence[CompileCommand]) -> list[Path]:
    """Link only objects compiled for this build, never leftover files on disk."""
    objects: set[Path] = set()
    for entry in commands:
        args = entry.arguments
        if args is None or "-o" not in args or args.index("-o") + 1 >= len(args):
            raise ValueError("Bear must provide compiler arguments with object outputs")
        if Path(entry.file).name != "win_main.c":
            objects.add((Path(entry.directory) / args[args.index("-o") + 1]).resolve())
    return sorted(objects)


def _build_peer(mode: HostMode) -> None:
    before = source_digest()
    harness = peer_tools_digest()
    build = STATE / f"host-{mode}"
    (build / "peer-build.json").unlink(missing_ok=True)
    _build_host(mode)
    commands = msgspec.json.decode(
        (build / "compile_commands.json").read_bytes(), type=list[CompileCommand]
    )
    entry = next(item for item in commands if Path(item.file).name == "win_main.c")
    if entry.arguments is None:
        raise ValueError("Bear must provide compiler argument arrays")
    args = list(entry.arguments)
    source_index = args.index(entry.file)
    output_index = args.index("-o") + 1
    args[output_index] = str(build / "peer_win_main.o")
    args.insert(source_index, "-Dmain=OBK_HostMain")

    def compile_response(arguments: Sequence[str | Path], name: str) -> None:
        response = build / f"{name}.rsp"
        response.write_text(shlex.join(str(arg) for arg in arguments[1:]) + "\n")
        run(
            [arguments[0], "@" + str(response)],
            cwd=Path(entry.directory),
            log=STATE / f"logs/{name}-{mode}.log",
        )

    compile_response(args, "build-peer-main")
    args = list(entry.arguments)
    args[source_index] = str(Path(__file__).parent / "peer.c")
    args[output_index] = str(build / "peer.o")
    args.insert(source_index, "-Werror")
    compile_response(args, "build-peer")
    raw_database = build / "peer-compile_commands.json"
    write_json(
        raw_database, [CompileCommand(entry.directory, str(Path(__file__).parent / "peer.c"), args)]
    )
    compilation_database(raw_database, STATE / "peer-ide/compile_commands.json", [(WORK, SOURCE)])
    objects = object_paths(commands)
    compile_response(
        [
            args[0],
            *objects,
            build / "peer_win_main.o",
            build / "peer.o",
            "-Wl,--wrap=HAL_RebootModule",
            "-Wl,--wrap=HAL_SetupWiFiOpenAccessPoint",
            "-Wl,--wrap=HTTPServer_Start",
            "-Wl,--wrap=HTTPServer_RunQuickTick",
            "-o",
            build / "miot-peer",
            *(
                [f"-fsanitize={'address' if mode == 'asan' else 'undefined'}"]
                if mode != "normal"
                else []
            ),
            "-lpthread",
            "-lm",
            "-lnsl",
        ],
        "link-peer",
    )
    if before != source_digest() or before != source_digest(WORK) or harness != peer_tools_digest():
        raise RuntimeError("Contribution sources changed during the build; rebuild the peer")
    write_json(
        build / "peer-build.json",
        PeerBuild(before, hashlib.sha256((build / "miot-peer").read_bytes()).hexdigest(), harness),
    )


def build_bl602(without: tuple[str, ...] = (), undefine: tuple[str, ...] = ()) -> None:
    """Build the BL602 firmware.

    Args:
        without: Commits to revert in the build workspace, such as to measure what each one changes.
            The checkout is left alone, and the version gains a `-without.<commits>` suffix.
        undefine: Feature switches to drop from the workspace's obk_config.h, such as ENABLE_HTTP_BATCHING,
            for features a revert cannot isolate. The version gains an `-undefined.<switches>` suffix.
    """
    with workspace_lock():
        _build_bl602(without, undefine)


def undefine_in_workspace(switches: Sequence[str]) -> None:
    config = WORK / "src/obk_config.h"
    text = config.read_text()
    for switch in switches:
        text, count = re.subn(
            rf"^#define[ \t]+{re.escape(switch)}[ \t]+1[ \t]*\n", "", text, flags=re.MULTILINE
        )
        if count != 1:
            raise ValueError(f"obk_config.h defines {switch} {count} times; expected once")
    config.write_text(text)


def revert_in_workspace(revision: str, commits: Sequence[str]) -> list[str]:
    """Revert commits of the checkout's HEAD in the build workspace, newest first, and return them abbreviated."""
    if output(["git", "status", "--porcelain", "--ignore-submodules=dirty"], cwd=SOURCE):
        raise ValueError("Commit the checkout's changes first; reverts apply to its HEAD")
    resolved = [
        output(["git", "rev-parse", f"{commit}^{{commit}}"], cwd=WORK) for commit in commits
    ]
    for commit in resolved:
        run(["git", "merge-base", "--is-ancestor", commit, revision], cwd=WORK)
    history = output(["git", "rev-list", "--topo-order", revision], cwd=WORK).split()
    newest_first = [commit for commit in history if commit in resolved]
    for commit in newest_first:
        run(["git", "revert", "--no-commit", commit], cwd=WORK)
    # pre_build.sh patches the SDK in place; a clean SDK gets only the remaining patches.
    run(["git", "checkout", "--", "."], cwd=WORK / "sdk/OpenBL602")
    return [commit[:8] for commit in newest_first]


def _build_bl602(without: Sequence[str] = (), undefine: Sequence[str] = ()) -> None:
    revision = snapshot()
    identity = build_identity()
    version = identity.version
    if without:
        version += f"-without.{'.'.join(revert_in_workspace(revision, without))}"
    if undefine:
        undefine_in_workspace(undefine)
        version += f"-undefined.{'.'.join(undefine)}"
    identity = BuildIdentity(version, identity.source_date_epoch)
    build = STATE / "bl602"
    build.mkdir(parents=True, exist_ok=True)
    # Upstream asks nproc explicitly in recursive make; cap it to the chosen job count.
    command_bin = STATE / "bin"
    command_bin.mkdir(exist_ok=True)
    nproc = command_bin / "nproc"
    nproc.write_text(f"#!/bin/sh\nprintf '%s\\n' '{jobs()}'\n")
    nproc.chmod(0o755)
    with stamped(build, identity, WORK / "sdk/OpenBL602/components"), content_tracked(build):
        run(
            firmware(
                [
                    "bear",
                    "--append",
                    "--output",
                    build / "compile_commands.json",
                    "--",
                    "make",
                    f"APP_VERSION={identity.version}",
                    "VARIANT=miotFan",
                    "OpenBL602",
                ]
            ),
            cwd=WORK,
            env={
                "PATH": f"{command_bin}:{os.environ['PATH']}",
                "SOURCE_DATE_EPOCH": identity.source_date_epoch,
            },
            log=STATE / "logs/build-bl602.log",
        )
    select_context("bl602")


def image(
    scripts: Annotated[tuple[Path, ...], tyro.conf.Positional],
    destination: Path = ROOT / "private/flash/openbeken.bin",
) -> None:
    """Write a complete flash image of the BL602 build with a startup script, and its OTA update.

    Everything outside the SDK image and the script's filesystem is erased flash.
    The OTA update carries only the firmware, so a module updated with it keeps its script and settings.

    Args:
        scripts: Concatenated in order into autoexec.bat, such as a device preset, then bench commands.
        destination: Image path; the generated script and the OTA update are kept beside it.
    """
    if not scripts:
        raise ValueError("Name at least one startup script")
    if destination.suffix != ".bin":
        raise ValueError(f"The image destination must be a .bin file, got {destination}")
    script = b""
    for path in scripts:
        lines = path.read_bytes()
        script += lines if lines.endswith(b"\n") else lines + b"\n"
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    startup = destination.with_suffix(".autoexec.bat")
    startup.touch(mode=0o600)
    startup.write_bytes(script)
    seed(startup, SDK_IMAGE, destination, capacity=FLASH_SIZE)
    update = destination.with_suffix(".bin.xz.ota")
    shutil.copyfile(SDK_OTA, update)
    for path in (destination, update):
        CONSOLE.print(
            f"SHA-256 {hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}", soft_wrap=True
        )


def main() -> None:
    tyro.extras.subcommand_cli_from_dict(
        {
            "setup": setup,
            "build-host": build_host,
            "test-host": test_host,
            "build-peer": build_peer,
            "build-msvc": build_msvc,
            "test-msvc": test_msvc,
            "build-bl602-alt": build_bl602_alt,
            "build-bl602": build_bl602,
            "image": image,
            "context": select_context,
        },
        description=__doc__,
    )


if __name__ == "__main__":
    main()
