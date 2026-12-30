"""Install commands shown to users must work when pasted into zsh."""

import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from macstrap import cli, compat
from macstrap.commands import upgrade_python

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def no_ansible(monkeypatch):
    monkeypatch.setitem(sys.modules, "ansible", None)
    monkeypatch.setattr(compat, "MIN_PYTHON_REMOTE", (3, 9))
    monkeypatch.setattr(upgrade_python, "MIN_PYTHON_REMOTE", (3, 9))


@pytest.mark.parametrize(
    "command", [compat.require_remote, upgrade_python.cmd_upgrade_python, cli._make_stub("run")]
)
def test_missing_ansible_hint(no_ansible, command):
    if command is compat.require_remote:
        import click

        command = click.command()(compat.require_remote)
    out = CliRunner().invoke(command, []).output
    assert "pipx install --force --include-deps 'macstrap[remote]'" in out
    assert "python3 -m pip install 'macstrap[remote]'" in out


def test_upgrade_python_uses_a_venv(monkeypatch):
    monkeypatch.setattr(upgrade_python, "MIN_PYTHON_REMOTE", (99, 0))
    monkeypatch.setattr(upgrade_python, "_brew_installed", lambda: True)
    monkeypatch.setattr(
        upgrade_python,
        "subprocess",
        SimpleNamespace(run=lambda *a, **k: subprocess.CompletedProcess(a, 0, "Python 3.x", "")),
    )
    result = CliRunner().invoke(upgrade_python.cmd_upgrade_python, [])
    assert result.exit_code == 0, result.output
    assert "/opt/homebrew/bin/python3 -m venv --clear ~/.macstrap/venv\n" in result.output
    assert "~/.macstrap/venv/bin/pip install 'macstrap[remote]'\n" in result.output


def test_no_unquoted_extra_in_install_commands():
    files = [ROOT / "README.md", ROOT / "install.sh", *(ROOT / "src").rglob("*.py")]
    bad = [
        f"{path.name}: {line.strip()}"
        for path in files
        for line in path.read_text().splitlines()
        if re.search(r"install .*(?<!')macstrap\\*\[remote\]", line)
    ]
    assert not bad
