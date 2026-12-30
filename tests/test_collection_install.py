"""Installing community.general must survive an Ansible Galaxy outage."""

import subprocess

import click
import pytest

from macstrap.commands import run


@pytest.fixture
def galaxy(monkeypatch):
    """Fake ansible-galaxy; `broken` lists the sources that fail."""
    calls: list[str] = []
    broken: set[str] = set()

    def fake_run(cmd, **_):
        source = "list" if "list" in cmd else "github" if "github.com" in cmd[-1] else "galaxy"
        calls.append(source)
        return subprocess.CompletedProcess(cmd, int(source in broken), galaxy_list[0], "")

    galaxy_list = [""]
    monkeypatch.setattr(run.subprocess, "run", fake_run)
    return calls, broken, galaxy_list


def test_already_installed(galaxy):
    calls, _, listed = galaxy
    listed[0] = "community.general 14.1.0"
    run._ensure_collection()
    assert calls == ["list"]


def test_installs_from_galaxy(galaxy):
    calls, _, _ = galaxy
    run._ensure_collection()
    assert calls == ["list", "galaxy"]


def test_falls_back_to_github(galaxy):
    calls, broken, _ = galaxy
    broken.add("galaxy")
    run._ensure_collection()
    assert calls == ["list", "galaxy", "github"]


def test_both_sources_down_is_a_clean_error(galaxy):
    _, broken, _ = galaxy
    broken.update({"galaxy", "github"})
    with pytest.raises(click.ClickException, match="was not changed"):
        run._ensure_collection()
