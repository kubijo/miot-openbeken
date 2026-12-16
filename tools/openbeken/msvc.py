"""Compile and link OpenBeken's MSVC project with clang-cl and lld-link and the pinned Windows SDK."""

import re
import shutil
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from xml.etree import ElementTree

from common import flake_packages, jobs, run

PROJECT = "openBeken_win32_mvsc2017.vcxproj"
CONFIGURATION = "'$(Configuration)|$(Platform)'=='Release|Win32'"
NAMESPACE = {"msbuild": "http://schemas.microsoft.com/developer/msbuild/2003"}
SIMULATOR_LIBRARIES = PureWindowsPath(r".\libs_for_simulator")
# CharacterSet MultiByte adds _MBCS,
# and the v143 toolset is MSVC 19.44.
COMPILE_FLAGS = (
    "--target=i686-pc-windows-msvc",
    "-fms-compatibility-version=19.44",
    "/nologo",
    "/MT",
    "/Od",
    "/w",
    "/D_MBCS",
    # MSVC only warns about these (C4013, C4047, C4133, C4716);
    # clang rejects them since C99.
    "-Wno-error=implicit-function-declaration",
    "-Wno-error=int-conversion",
    "-Wno-error=incompatible-function-pointer-types",
    "-Wno-error=return-mismatch",
    # SDL 2.24.2's SDL_endian.h:40 defines _m_prefetch under __clang__,
    # which clang 21 already declares as a builtin.
    "/D__PRFCHWINTRIN_H",
)
# MSVC lets src/win_stubs.c:28 define a function named __asm__; clang reserves the GNU keyword.
# Callers compile as inline assembly and clang's intrinsic headers use it, so only the stub is renamed.
SOURCE_FLAGS = {PureWindowsPath(r"src\win_stubs.c"): ("/D__asm__=OBK_AsmStub",)}
# Includes spelled differently from the files on disk, which Windows file systems ignore:
# freeglut wants <GL/glu.h> for the SDK's um/gl/GLU.h, and Texture.cpp <IL/IL.h> for DevIL's il.h.
MISCASED_HEADERS = ("GL/gl.h", "GL/glu.h", "IL/IL.h", "IL/ILU.h", "IL/ILUT.h")
LIBRARY_PRAGMA = re.compile(rb'#pragma\s+comment\s*\(\s*lib\s*,\s*"([^"]+)"')
# Microsoft.Cpp props link these into every application,
# unless a project overrides AdditionalDependencies.
DEFAULT_LIBRARIES = (
    "kernel32.lib",
    "user32.lib",
    "gdi32.lib",
    "winspool.lib",
    "comdlg32.lib",
    "advapi32.lib",
    "shell32.lib",
    "ole32.lib",
    "oleaut32.lib",
    "uuid.lib",
    "odbc32.lib",
    "odbccp32.lib",
)


@dataclass(frozen=True)
class Project:
    sources: list[PureWindowsPath]
    defines: list[str]
    includes: list[PureWindowsPath]
    library_paths: list[PureWindowsPath]


def release_settings(root: ElementTree.Element, tool: str, setting: str) -> list[str]:
    group = root.find(f'msbuild:ItemDefinitionGroup[@Condition="{CONFIGURATION}"]', NAMESPACE)
    value = (
        None
        if group is None
        else group.findtext(f"msbuild:{tool}/msbuild:{setting}", None, NAMESPACE)
    )
    if value is None:
        raise ValueError(f"{PROJECT} has no Release|Win32 {tool} {setting}")
    return [item for item in value.split(";") if item and not item.startswith("%(")]


def excluded(item: ElementTree.Element) -> bool:
    return any(
        flag.get("Condition", CONFIGURATION) == CONFIGURATION and flag.text == "true"
        for flag in item.findall("msbuild:ExcludedFromBuild", NAMESPACE)
    )


def load_project(path: Path) -> Project:
    root = ElementTree.parse(path).getroot()
    return Project(
        sources=[
            PureWindowsPath(item.attrib["Include"])
            for item in root.iterfind("msbuild:ItemGroup/msbuild:ClCompile", NAMESPACE)
            if not excluded(item)
        ],
        defines=list(dict.fromkeys(release_settings(root, "ClCompile", "PreprocessorDefinitions"))),
        includes=[
            PureWindowsPath(item)
            for item in release_settings(root, "ClCompile", "AdditionalIncludeDirectories")
        ],
        library_paths=[
            PureWindowsPath(item)
            for item in release_settings(root, "Link", "AdditionalLibraryDirectories")
        ],
    )


def ninja_path(path: Path) -> str:
    return re.sub(r"([ :$])", r"$\1", str(path))


def ninja_flag(flag: str) -> str:
    """Escape a flag for a Ninja command line, quoting it for the shell when it has spaces."""
    escaped = flag.replace("$", "$$")
    return f'"{escaped}"' if " " in escaped else escaped


def find_folded(root: Path, relative: str) -> Path | None:
    current = root
    for part in PurePosixPath(relative).parts:
        if not current.is_dir():
            return None
        match = next(
            (child for child in current.iterdir() if child.name.casefold() == part.casefold()), None
        )
        if match is None:
            return None
        current = match
    return current


def link_case_aliases(aliases: Path, names: Iterable[str], roots: Sequence[Path]) -> None:
    """Link each name that no root spells exactly to its first case-insensitive match."""
    for name in names:
        if any((root / name).exists() for root in roots):
            continue
        target = next((match for root in roots if (match := find_folded(root, name))), None)
        if target is not None:
            link = aliases / name
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(target)


def build(work: Path, state: Path) -> None:
    """Build the Release|Win32 executable."""
    sdk, simulator_source = flake_packages("msvc-sdk", "obk-simulator")
    simulator = simulator_source / "simulator/libs_for_simulator"
    project = load_project(work / PROJECT)

    def resolve(path: PureWindowsPath) -> Path:
        if path.is_relative_to(SIMULATOR_LIBRARIES):
            return simulator / path.relative_to(SIMULATOR_LIBRARIES).as_posix()
        return work / path.as_posix()

    build_dir = state / "msvc"
    include_aliases = build_dir / "include-aliases"
    library_aliases = build_dir / "library-aliases"
    for aliases in (include_aliases, library_aliases):
        shutil.rmtree(aliases, ignore_errors=True)
        aliases.mkdir(parents=True)
    includes = [resolve(path) for path in project.includes]
    system_includes = [
        sdk / "crt/include",
        sdk / "sdk/include/ucrt",
        sdk / "sdk/include/um",
        sdk / "sdk/include/shared",
    ]
    link_case_aliases(include_aliases, MISCASED_HEADERS, [*includes, *system_includes])
    compile_flags = [
        *COMPILE_FLAGS,
        *[f"/D{define}" for define in project.defines],
        *[f"/I{path}" for path in includes],
        *[f"/imsvc{path}" for path in [*system_includes, include_aliases]],
    ]
    library_paths = [
        *[resolve(path) for path in project.library_paths],
        sdk / "crt/lib/x86",
        sdk / "sdk/lib/ucrt/x86",
        sdk / "sdk/lib/um/x86",
    ]
    pragma_libraries = sorted(
        {
            name.decode()
            for source in project.sources
            for name in LIBRARY_PRAGMA.findall((work / source.as_posix()).read_bytes())
        }
    )
    link_case_aliases(library_aliases, pragma_libraries, library_paths)
    library_paths.append(library_aliases)
    executable = build_dir / "openBeken_win32.exe"
    objects: list[Path] = []
    lines = [
        "rule cc",
        f"  command = clang-cl {' '.join(map(ninja_flag, compile_flags))} $flags /showIncludes /c $in /Fo$out",
        "  deps = msvc",
        "  description = clang-cl $in",
        "rule link",
        "  command = lld-link @$out.rsp",
        "  rspfile = $out.rsp",
        "  rspfile_content = $in_newline $flags",
        "  description = lld-link $out",
    ]
    for source in project.sources:
        if ".." in source.parts:
            raise ValueError(f"{PROJECT} builds a source outside the project: {source}")
        path = work / source.as_posix()
        target = build_dir / "obj" / source.with_suffix(".obj").as_posix()
        objects.append(target)
        lines.append(f"build {ninja_path(target)}: cc {ninja_path(path)}")
        if flags := SOURCE_FLAGS.get(source):
            lines.append(f"  flags = {' '.join(map(ninja_flag, flags))}")
    link_flags = [
        "/nologo",
        "/machine:x86",
        "/subsystem:console",
        f"/out:{executable}",
        # WinMenuBar.cpp:18 adds the DLL runtime's vcruntime.lib, which nfd.lib's /MD objects need.
        # Left to that directive, lld-link reports ___vcrt_InitializeCriticalSectionEx
        # in it and in /MT's libvcruntime.lib as a duplicate.
        "libvcruntime.lib",
        *[f"/libpath:{path}" for path in library_paths],
        *DEFAULT_LIBRARIES,
    ]
    lines += [
        f"build {ninja_path(executable)}: link {' '.join(map(ninja_path, objects))}",
        f"  flags = {' '.join(map(ninja_flag, link_flags))}",
        "",
    ]
    build_dir.mkdir(parents=True, exist_ok=True)
    (build_dir / "build.ninja").write_text("\n".join(lines))
    run(
        ["ninja", "-C", build_dir, f"-j{jobs()}", "-k", "0"],
        cwd=work,
        log=state / "logs/build-msvc.log",
        label=f"MSVC Release|Win32, {len(objects)} sources",
        timeout=3600,
    )


def test(state: Path) -> None:
    """Run the selftests under Wine as upstream's Windows CI does, beside the simulator's DLLs."""
    wine, simulator_source = flake_packages("wine", "obk-simulator")
    directory = state / "msvc-run"
    shutil.rmtree(directory, ignore_errors=True)
    directory.mkdir(parents=True)
    executable = directory / "openBeken_win32.exe"
    shutil.copyfile(state / "msvc/openBeken_win32.exe", executable)
    for library in (simulator_source / "simulator").glob("*.dll"):
        shutil.copyfile(library, directory / library.name)
    run(
        [wine / "bin/wine", executable, "-runUnitTests", "2"],
        cwd=directory,
        env={
            "WINEPREFIX": str(state / "wine"),
            "WINEDEBUG": "-all",
            # No display drivers, so no window can open; no Mono or Gecko install prompts.
            "WINEDLLOVERRIDES": "winex11.drv,winewayland.drv,mscoree,mshtml=",
        },
        log=state / "logs/test-msvc.log",
        label="MSVC selftests under Wine",
        timeout=1800,
    )
