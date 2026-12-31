"""The server role applies, previews and verifies pmset settings."""

from __future__ import annotations

import subprocess
from pathlib import Path

import click
import pytest

from macstrap.commands.setup_server_mode import _PMSET_SETTINGS
from macstrap.commands.verify import _build_check_script, _print_automount, _print_power
from macstrap.config import SERVER_DEFAULTS, load_settings

CUSTOM = """\
Battery Power:
 Sleep On Power Button 1
 sleep                1
 womp                 1
AC Power:
 Sleep On Power Button 1
 sleep                0
 womp                 1
"""


def test_applies_only_what_differs(fake_mac) -> None:
    fake_mac.set_pmset(CUSTOM)
    r = fake_mac.run(roles={"server": True}, server={"sleep": 0, "womp": 1})
    assert r.returncode == 0, r.stdout + r.stderr
    assert fake_mac.calls() == ["pmset -a sleep 0"]
    r = fake_mac.run(roles={"server": True}, server={"sleep": 0, "womp": 1})
    assert r.returncode == 0, r.stdout + r.stderr
    assert fake_mac.calls() == ["pmset -a sleep 0"]
    assert "already correct" in r.stdout


def test_check_previews_without_applying(fake_mac) -> None:
    fake_mac.set_pmset(CUSTOM)
    r = fake_mac.run(check=True, roles={"server": True}, server={"sleep": 0, "womp": 0})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Would set: sleep=0, womp=0" in r.stdout
    assert fake_mac.calls() == []


def test_fails_when_pmset_silently_ignores_a_setting(fake_mac) -> None:
    fake_mac.set_pmset(CUSTOM, honour=False)
    r = fake_mac.run(roles={"server": True}, server={"sleep": 0})
    assert r.returncode != 0
    assert "pmset sleep is 1/0, expected 0" in r.stdout


def test_unsupported_setting_only_warns(fake_mac) -> None:
    fake_mac.set_pmset(CUSTOM)
    r = fake_mac.run(roles={"server": True}, server={"autorestart": 1})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "does not report 'autorestart'" in r.stdout


def test_verify_script_reports_each_power_source(fake_mac, capsys) -> None:
    fake_mac.set_pmset(CUSTOM)
    server = {"sleep": 0, "womp": 1, "autorestart": 1}
    script = _build_check_script({}, server).replace(
        'export PATH="', f'export PATH="{fake_mac.fakebin}:', 1
    )
    out = subprocess.run(["bash", "-s"], input=script, capture_output=True, text=True).stdout
    assert _print_power(out, server) is True
    shown = capsys.readouterr().out
    assert "sleep = 0  (is 0,1)" in shown
    assert "✓  womp = 1" in shown
    assert "autorestart = 1  (not reported by pmset)" in shown
    assert _print_power(out, {"womp": 1}) is False


def test_local_command_uses_the_same_defaults() -> None:
    assert {a[0]: int(a[1]) for _, a in _PMSET_SETTINGS} == SERVER_DEFAULTS


def test_server_settings_merge_over_defaults(tmp_path: Path) -> None:
    (tmp_path / "settings.toml").write_text(
        "[server]\ndisplaysleep = 10\npowernap = false\nslep = 1\n"
    )
    s = load_settings([tmp_path])
    assert s.server == {**SERVER_DEFAULTS, "displaysleep": 10, "powernap": 0}
    assert "did you mean 'sleep'?" in s.warnings[0]


def test_server_values_must_be_integers(tmp_path: Path) -> None:
    (tmp_path / "settings.toml").write_text('[server]\nsleep = "never"\n')
    with pytest.raises(click.ClickException, match="non-negative integer"):
        load_settings([tmp_path])


def test_automount_is_set_once_and_only_when_asked(fake_mac) -> None:
    fake_mac.set_pmset(CUSTOM)
    state = fake_mac.root / "automount"
    fake_mac._script(
        fake_mac.fakebin / "defaults",
        f'if [ "$1" = read ]; then cat "{state}"; '
        f'else echo "defaults $1 $3 $5" >> "{fake_mac.log}"; echo 1 > "{state}"; fi',
    )
    write = "defaults write AutomountDisksWithoutUserLogin true"
    for kwargs, calls in (({}, []), ({"automount": True, "check": True}, []),
                          ({"automount": True}, [write]), ({"automount": True}, [write])):
        r = fake_mac.run(roles={"server": True}, server={"womp": 1}, **kwargs)
        assert r.returncode == 0, r.stdout + r.stderr
        assert fake_mac.calls() == calls


def test_automount_setting_and_report(tmp_path: Path) -> None:
    (tmp_path / "settings.toml").write_text("[server]\nautomount = true\n")
    s = load_settings([tmp_path])
    assert s.automount is True and s.server == SERVER_DEFAULTS and not s.warnings
    assert "AUTOMOUNT:" in _build_check_script({}, {}, True)
    assert "AUTOMOUNT:" not in _build_check_script({}, {})
    assert _print_automount("AUTOMOUNT:1\n") is False
    assert _print_automount("AUTOMOUNT:\n") is True
    (tmp_path / "settings.toml").write_text("[server]\nautomount = 1\n")
    with pytest.raises(click.ClickException, match="true or false"):
        load_settings([tmp_path])
