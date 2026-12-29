"""setup-server-mode must report failures instead of claiming success."""

from __future__ import annotations

import subprocess

import pytest
from click.testing import CliRunner

from macstrap.commands import setup_server_mode as mod

WANTED = {"sleep": "0", "displaysleep": "0", "disksleep": "0", "autorestart": "1", "womp": "1"}


def _section(title: str, values: dict[str, str]) -> str:
    return f"{title}:\n" + "".join(f" {k:<20} {v}\n" for k, v in values.items())


@pytest.fixture
def pmset(monkeypatch):
    """Fake pmset: returns `custom` as current settings, fails keys in `fail`."""
    state = {"custom": "", "fail": set(), "set": []}

    def run(cmd, **kwargs):
        if cmd[:3] == ["sudo", "pmset", "-a"]:
            state["set"].append(cmd[3])
            failed = cmd[3] in state["fail"]
            return subprocess.CompletedProcess(cmd, int(failed), "", "denied" if failed else "")
        assert cmd[0] == "pmset"
        return subprocess.CompletedProcess(cmd, 0, state["custom"], "")

    monkeypatch.setattr(mod.subprocess, "run", run)
    monkeypatch.setattr(mod.sys, "platform", "darwin")
    return state


def _invoke():
    return CliRunner().invoke(mod.cmd_setup_server_mode)


def test_all_failures_exit_nonzero(pmset) -> None:
    pmset["fail"] = set(WANTED)
    r = _invoke()
    assert r.exit_code == 1
    assert "already configured" not in r.output
    assert "denied" in r.output


def test_partial_failure_exits_nonzero(pmset) -> None:
    pmset["fail"] = {"womp"}
    r = _invoke()
    assert r.exit_code == 1
    assert pmset["set"] == list(WANTED)  # keeps going after a failure


def test_success(pmset) -> None:
    r = _invoke()
    assert r.exit_code == 0
    assert "5 setting(s) applied" in r.output


def test_already_configured_is_a_noop(pmset) -> None:
    pmset["custom"] = _section("AC Power", WANTED)
    r = _invoke()
    assert r.exit_code == 0
    assert pmset["set"] == []
    assert "already configured" in r.output


def test_setting_must_match_every_power_source(pmset) -> None:
    pmset["custom"] = _section("Battery Power", {**WANTED, "sleep": "1"}) + _section(
        "AC Power", WANTED
    )
    r = _invoke()
    assert r.exit_code == 0
    assert pmset["set"] == ["sleep"]
