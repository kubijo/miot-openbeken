"""Build receipts must follow editable inputs and the dependency actually compiled."""

import subprocess
from pathlib import Path

import pytest

from tools.common import CompileCommand
from tools.openbeken import manage


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def commit(root: Path, message: str) -> str:
    git(root, "add", ".")
    git(
        root,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-qm",
        message,
    )
    return git(root, "rev-parse", "HEAD")


def source_repo(root: Path) -> Path:
    root.mkdir()
    git(root, "init", "-q")
    (root / "src").mkdir()
    (root / "src/driver.c").write_text("int driver(void) { return 0; }\n")
    (root / "Makefile").write_text("berry:; @echo old\n")
    (root / "custom.mk").write_text("all:; @echo build\n")
    git(root, "add", ".")
    return root


def test_makefile_changes_invalidate_receipt(tmp_path: Path) -> None:
    root = source_repo(tmp_path / "source")
    before = manage.source_digest(root)
    (root / "Makefile").write_text("berry:; @echo new-prebuild\n")
    assert manage.source_digest(root) != before


def test_gitlink_revision_changes_invalidate_receipt(tmp_path: Path) -> None:
    root = source_repo(tmp_path / "source")
    git(root, "update-index", "--add", "--cacheinfo", "160000," + "a" * 40 + ",libraries/berry")
    before = manage.source_digest(root)
    git(root, "update-index", "--cacheinfo", "160000," + "b" * 40 + ",libraries/berry")
    assert manage.source_digest(root) != before


@pytest.mark.parametrize("initialized", [False, True])
def test_build_dependency_follows_local_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, initialized: bool
) -> None:
    dependency = tmp_path / "dependency"
    dependency.mkdir()
    git(dependency, "init", "-q")
    (dependency / "source.c").write_text("old\n")
    old = commit(dependency, "old dependency")
    (dependency / "source.c").write_text("new\n")
    new = commit(dependency, "new dependency")
    root = source_repo(tmp_path / "source")
    git(
        root,
        "-c",
        "protocol.file.allow=always",
        "submodule",
        "add",
        str(dependency),
        "libraries/berry",
    )
    git(root / "libraries/berry", "checkout", "-q", old)
    commit(root, "parent pins old dependency")
    work = tmp_path / "workspace"
    subprocess.run(["git", "clone", "-q", "--shared", str(root), str(work)], check=True)
    if initialized:
        git(
            work, "-c", "protocol.file.allow=always", "submodule", "update", "--init", "--recursive"
        )
        assert git(work / "libraries/berry", "rev-parse", "HEAD") == old
    before = manage.source_digest(root)
    git(root / "libraries/berry", "checkout", "-q", new)
    assert manage.source_digest(root) != before
    monkeypatch.setattr(manage, "SOURCE", root)
    monkeypatch.setattr(manage, "WORK", work)
    manage.sync_host_dependencies()
    assert git(work / "libraries/berry", "rev-parse", "HEAD") == new
    # make berry repeats this command; it must not restore the parent's old pin.
    git(work, "submodule", "update", "--init", "--recursive", "libraries/berry")
    assert git(work / "libraries/berry", "rev-parse", "HEAD") == new
    assert manage.source_digest(work) == manage.source_digest(root)
    assert old in git(root, "ls-files", "--stage", "libraries/berry")
    (root / "libraries/berry/source.c").write_text("unrecorded change\n")
    with pytest.raises(ValueError, match="local changes"):
        manage.source_digest(root)


def test_peer_link_ignores_orphan_objects(tmp_path: Path) -> None:
    (tmp_path / "stale.c.o").touch()
    current = tmp_path / "current.c.o"
    current.touch()
    commands = [
        CompileCommand(str(tmp_path), "current.c", ["cc", "-c", "current.c", "-o", current.name]),
        CompileCommand(
            str(tmp_path), "win_main.c", ["cc", "-c", "win_main.c", "-o", "win_main.c.o"]
        ),
    ]
    assert manage.object_paths(commands) == [current]


def test_workspace_builds_exclude_each_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manage, "STATE", tmp_path)
    with (
        manage.workspace_lock(),
        pytest.raises(RuntimeError, match="Another OpenBeken"),
        manage.workspace_lock(),
    ):
        pytest.fail("Concurrent snapshot mutation was permitted")
    with manage.workspace_lock():
        pass


def test_missing_object_output_is_rejected(tmp_path: Path) -> None:
    command = CompileCommand(str(tmp_path), "driver.c", ["cc", "-c", "driver.c", "-o"])
    with pytest.raises(ValueError, match="object outputs"):
        manage.object_paths([command])


def test_only_contribution_warnings_are_reported() -> None:
    upstream, contribution, header, note, inclusion = (
        "src/cmnds/cmd_main.c:131:50: warning: unused parameter 'context' [-Wunused-parameter]",
        "src/driver/drv_miot.c:42:7: warning: unused variable 'x' [-Wunused-variable]",
        "src/cmnds/../driver/drv_miot.h:10:5: warning: unused function 'y' [-Wunused-function]",
        "src/driver/drv_miot.c:50:1: note: declared here",
        "In file included from src/driver/drv_miot.h:3,",
    )
    log = f"{upstream}\n{contribution}\n{header}\n{note}\n{inclusion}"
    assert manage.contribution_warnings(log) == [contribution, header]


def test_image_refuses_to_overwrite_a_script_named_as_its_destination(tmp_path: Path) -> None:
    script = tmp_path / "netdiag.bat"
    _ = script.write_text("echo bench\n")
    with pytest.raises(ValueError, match=r"\.bin file"):
        manage.image((script,), destination=script)
    assert script.read_text() == "echo bench\n"
    assert sorted(tmp_path.iterdir()) == [script]
