"""Exercise compiler database rebasing and its input validation."""

import shlex
from pathlib import Path

import msgspec
import pytest

from tools.common import CompileCommand, compilation_database, write_json


@pytest.mark.parametrize("command_string", [False, True])
def test_compilation_database_rebases_sources_and_keeps_flags(
    tmp_path: Path, command_string: bool
) -> None:
    staged = tmp_path / "build"
    original = tmp_path / "source"
    for directory in (staged, original):
        (directory / "include").mkdir(parents=True)
        (directory / "sample file.c").write_text("int main(void) { return 0; }\n")
    source = staged / "sample file.c"
    arguments = [
        "gcc",
        "-DKEEP=1",
        f"-I{staged / 'include'}",
        "-fno-ipa-sra",
        "-c",
        str(source),
        "-o",
        "sample.o",
    ]
    raw = tmp_path / "raw.json"
    destination = tmp_path / "compile_commands.json"
    entry = CompileCommand(
        directory=str(staged),
        file=str(source),
        arguments=None if command_string else arguments,
        command=shlex.join(arguments) if command_string else None,
    )
    write_json(raw, [entry])
    compilation_database(raw, destination, [(staged, original)])
    commands = msgspec.json.decode(destination.read_bytes(), type=list[CompileCommand])
    assert len(commands) == 1
    command = commands[0]
    assert command.file == str(original / source.name)
    assert command.arguments is not None
    assert command.file in command.arguments
    assert f"-I{original / 'include'}" in command.arguments
    assert "-DKEEP=1" in command.arguments
    assert "-isystem" in command.arguments
    assert "-o" not in command.arguments
    assert "sample.o" not in command.arguments
    assert "-fno-ipa-sra" not in command.arguments


def test_compilation_database_rejects_malformed_arguments(tmp_path: Path) -> None:
    raw = tmp_path / "raw.json"
    write_json(raw, [{"directory": str(tmp_path), "file": "test.c", "arguments": [123]}])
    with pytest.raises(msgspec.ValidationError, match="Expected `str`"):
        compilation_database(raw, tmp_path / "out.json", [])


def test_compilation_database_rejects_missing_arguments(tmp_path: Path) -> None:
    raw = tmp_path / "raw.json"
    write_json(raw, [{"directory": str(tmp_path), "file": "test.c"}])
    with pytest.raises(ValueError, match="No compiler arguments"):
        compilation_database(raw, tmp_path / "out.json", [])
