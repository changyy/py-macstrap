"""`macstrap verify`: layered dirs, role filter, App Store and script checks."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from macstrap.commands import verify as mod


@pytest.fixture
def target(tmp_path: Path, monkeypatch):
    """Run the generated check script in a local bash instead of over SSH."""
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    mas = fakebin / "mas"
    mas.write_text("#!/bin/bash\necho ' 497799835  Xcode  (26.0)'\n")
    mas.chmod(0o755)
    real_run = subprocess.run

    def run(cmd, input, **kwargs):
        assert cmd[0] == "ssh" and cmd[-1] == "bash -s"
        script = input.replace('export PATH="', f'export PATH="{fakebin}:', 1)
        return real_run(["bash", "-s"], input=script, **kwargs)

    monkeypatch.setattr(mod.subprocess, "run", run)
    return tmp_path


def make(root: Path, name: str, **files: str) -> str:
    d = root / name
    d.mkdir()
    for key, text in files.items():
        fname = "settings.toml" if key == "settings" else f"packages-{key}.txt"
        (d / fname).write_text(text)
    return str(d)


def verify(*dirs: str):
    args = ["tester@fakemac"]
    for d in dirs:
        args += ["--dir", d]
    return CliRunner().invoke(mod.cmd_verify, args)


def test_layered_dirs_are_all_checked(target) -> None:
    base = make(target, "base", appstore="497799835\n")
    host = make(target, "host", appstore="111\n", scripts="https://a.invalid/x.sh | true\n")
    r = verify(base, host)
    assert r.exit_code == 1, r.output
    assert "App Store (1/2)" in r.output
    assert "Install scripts (1/1)" in r.output
    assert "2 installed, 1 missing" in r.output


def test_appstore_id_must_match_exactly(target) -> None:
    r = verify(make(target, "a", appstore="4977998\n"))
    assert r.exit_code == 1, r.output


def test_check_command_reading_stdin_does_not_swallow_the_script(target) -> None:
    scripts = (
        "https://a.invalid/1.sh | cat\n"
        "https://a.invalid/2.sh | test \"it's\" = \"it's\"\n"
        "https://a.invalid/3.sh | exit 3\n"
    )
    r = verify(make(target, "a", scripts=scripts))
    assert r.exit_code == 1, r.output
    assert "2 installed, 1 missing" in r.output


def test_script_without_check_is_unknown_not_missing(target) -> None:
    r = verify(make(target, "a", scripts="https://a.invalid/1.sh\n"))
    assert r.exit_code == 0, r.output
    assert "1 cannot be checked" in r.output


def test_disabled_roles_are_skipped(target) -> None:
    d = make(target, "a", appstore="111\n", settings="[roles]\nappstore = false\n")
    r = verify(d)
    assert r.exit_code == 0, r.output
    assert "appstore: off in settings, 1 package(s) not checked" in r.output
