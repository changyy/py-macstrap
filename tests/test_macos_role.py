"""The macos role sets only the declared preferences, and only when they differ."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import click
import pytest

from macstrap.commands.verify import _print_macos
from macstrap.config import load_settings
from macstrap.macos import build_check_script

CLOCK = {"clock_24h": True, "clock_seconds": True}


@pytest.fixture
def mac(fake_mac):
    """Fake `defaults` that keeps each value in a file and logs writes."""
    store = fake_mac.root / "defaults"
    store.mkdir()
    fake_mac._script(fake_mac.fakebin / "defaults", f'''
f="{store}/$2.$3"
case "$1" in
  read) cat "$f" 2>/dev/null ;;
  write) echo "defaults $*" >> "{fake_mac.log}"
         [ "$5" = true ] && echo 1 > "$f" || echo 0 > "$f" ;;
esac''')
    fake_mac._script(fake_mac.fakebin / "killall", f'echo "killall $*" >> "{fake_mac.log}"; exit 1')
    return fake_mac


def verify(mac, wanted) -> bool:
    out = subprocess.run(
        ["bash", "-s"], input=build_check_script(wanted), capture_output=True, text=True,
        env={**os.environ, "PATH": f"{mac.fakebin}:{os.environ['PATH']}"},
    ).stdout
    return _print_macos(out, wanted)


def test_sets_what_differs_once(mac) -> None:
    assert verify(mac, CLOCK) is True
    r = mac.run(macos=CLOCK)
    assert r.returncode == 0, r.stdout + r.stderr  # also when there is no menu bar
    expected = [
        "defaults write NSGlobalDomain AppleICUForce24HourTime -bool true",
        "defaults write com.apple.menuextra.clock ShowSeconds -bool true",
        "killall ControlCenter",
    ]
    assert mac.calls() == expected
    assert verify(mac, CLOCK) is False

    r = mac.run(macos=CLOCK)
    assert "already correct" in r.stdout
    assert "changed=0" in r.stdout
    assert mac.calls() == expected


def test_false_turns_a_preference_off(mac) -> None:
    mac.run(macos=CLOCK)
    r = mac.run(macos={"clock_seconds": False})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "defaults write com.apple.menuextra.clock ShowSeconds -bool false" in mac.calls()
    assert verify(mac, {"clock_24h": True, "clock_seconds": False}) is False


def test_check_only_previews(mac) -> None:
    r = mac.run(check=True, macos=CLOCK)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Would set: clock_24h, clock_seconds" in r.stdout
    assert mac.calls() == []


def test_nothing_declared_changes_nothing(mac) -> None:
    r = mac.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert mac.calls() == []


def test_settings_merge_and_reject_mistakes(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    for d, text in ((a, "[macos]\nclock_24h = true\nclock_seconds = true\nclock_second = true\n"),
                    (b, "[macos]\nclock_seconds = false\n")):
        d.mkdir()
        (d / "settings.toml").write_text(text)
    s = load_settings([a, b])
    assert s.macos == {"clock_24h": True, "clock_seconds": False}
    assert "did you mean 'clock_seconds'?" in s.warnings[0]
    (b / "settings.toml").write_text("[macos]\nclock_24h = 1\n")
    with pytest.raises(click.ClickException, match="must be true or false"):
        load_settings([b])
