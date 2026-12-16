"""The physical-fan lab keeps polling through fan restarts and never leaves a plaintext login."""

import http.client
import subprocess
from pathlib import Path
from typing import Never

import fan
import manage as manager
import pytest
from manage import new_session


def test_truncated_reply_counts_as_not_answering(monkeypatch: pytest.MonkeyPatch) -> None:
    def truncated(_url: str, **_kwargs: object) -> Never:
        raise http.client.IncompleteRead(b"{", 10)

    monkeypatch.setattr(fan.urllib.request, "urlopen", truncated)
    assert isinstance(fan.try_fan_info("192.0.2.1"), str)


@pytest.mark.parametrize(
    ("log", "logged_in"),
    [
        ("New client connected from 192.0.2.1:50123 as OpenBL602 (p2, c1, k60, u'fan').", True),
        ("New client connected from 172.18.0.3:40000 as homeassistant (p2, c1, k60).", False),
        ("New client connected from 192.0.2.1:50123 as other (p2, c1, k60, u'fanatic').", False),
    ],
)
def test_only_the_fans_own_login_counts_as_connected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, log: str, *, logged_in: bool
) -> None:
    monkeypatch.setattr(manager, "STATE", tmp_path)
    session = new_session(tmp_path / "fan", 1_234, 5_678)

    def logs(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 0, f"1765790000: {log}\n", "")

    monkeypatch.setattr(fan.subprocess, "run", logs)
    assert fan.fan_logged_in(session, "fan") is logged_in


def test_rerun_without_flags_keeps_the_saved_fan_and_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fan, "DIRECTORY", tmp_path)
    fan.save_settings(fan.Settings("10.0.0.7", 18_830, "fan", "secret"))
    assert fan.load_settings(None, None) == fan.Settings("10.0.0.7", 18_830, "fan", "secret")
    assert fan.load_settings("10.0.0.8", None).lan_port == 18_830
    assert (tmp_path / "fan.json").stat().st_mode & 0o777 == 0o600


def test_first_run_needs_the_fan_address(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fan, "DIRECTORY", tmp_path)
    with pytest.raises(SystemExit):
        _ = fan.load_settings(None, None)
    assert fan.load_settings("10.0.0.7", None).fan_address == "10.0.0.7"


@pytest.mark.parametrize("label", ["../escape", "speed/3", ""])
def test_record_rejects_labels_outside_its_capture_directory(label: str) -> None:
    with pytest.raises(SystemExit):
        fan.record(label)


def test_failed_hash_leaves_no_plaintext_login(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(manager, "STATE", tmp_path)
    session = new_session(tmp_path / "fan", 1_234, 5_678)

    def failing(*_args: object, **_kwargs: object) -> Never:
        raise RuntimeError("compose run failed")

    monkeypatch.setattr(fan, "compose", failing)
    settings = fan.Settings("192.0.2.1", 1_883, "fan", "secret")
    with pytest.raises(RuntimeError):
        fan.prepare(session, settings)
    assert not list((session.path / "broker").glob("passwords*"))
