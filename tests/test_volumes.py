"""The volume guard must stop a run before anything is installed."""

from __future__ import annotations

import plistlib
from pathlib import Path

import click
import pytest

from macstrap.commands.verify import _print_volumes
from macstrap.config import load_settings
from macstrap.volumes import Volume, build_check_script, parse_check_output

UUID = "11111111-2222-3333-4444-555555555555"
GOOD = {"VolumeUUID": UUID, "MountPoint": "/Volumes/Work", "WritableVolume": True,
        "FilesystemName": "APFS", "GlobalPermissionsEnabled": True}
WANT = Volume(UUID, case_sensitive=False, owners=True, mount_point="/Volumes/Work")


def attach(fake_mac, **changes) -> None:
    """Fake diskutil that knows exactly one volume."""
    info = {k: v for k, v in {**GOOD, **changes}.items() if v is not None}
    plist = fake_mac.root / "disk.plist"
    plist.write_bytes(plistlib.dumps(info))
    fake_mac._script(
        fake_mac.fakebin / "diskutil", f'[ "$3" = {UUID} ] && cat "{plist}" || exit 1'
    )


def run_guarded(fake_mac, volumes, **kwargs):
    fake_mac.install_brew()
    return fake_mac.run(roles={"homebrew": True, "shell": True}, homebrew_packages=["jq"],
                        volumes=volumes, **kwargs)


def test_matching_volume_lets_the_run_continue(fake_mac) -> None:
    attach(fake_mac)
    r = run_guarded(fake_mac, {"work": WANT})
    assert r.returncode == 0, r.stdout + r.stderr
    assert fake_mac.calls() == ["homebrew jq"]


@pytest.mark.parametrize("check", [False, True])
def test_wrong_volume_stops_before_any_install(fake_mac, check: bool) -> None:
    attach(fake_mac, GlobalPermissionsEnabled=False)
    r = run_guarded(fake_mac, {"work": WANT}, check=check)
    assert r.returncode != 0
    assert "work: /Volumes/Work has owners = false, expected true" in r.stdout
    assert "Check Xcode CLT" not in r.stdout
    assert fake_mac.calls() == []
    assert not (fake_mac.home / ".zshrc").exists()


def test_one_missing_volume_of_two_stops_the_run(fake_mac) -> None:
    attach(fake_mac)
    other = Volume("99999999-2222-3333-4444-555555555555")
    r = run_guarded(fake_mac, {"work": WANT, "code": other})
    assert r.returncode != 0
    assert "code: not connected" in r.stdout
    assert fake_mac.calls() == []


@pytest.mark.parametrize("changes, want, detail", [
    ({}, WANT, None),
    ({"MountPoint": ""}, WANT, "not mounted"),
    ({"MountPoint": None}, WANT, "not mounted"),
    ({"MountPoint": "/Volumes/Work 1"}, WANT, "mounted at /Volumes/Work 1"),
    ({"WritableVolume": False}, WANT, "read-only"),
    ({"FilesystemName": "Case-sensitive APFS"}, WANT, "expected case_sensitive = false"),
    ({"FilesystemName": None}, WANT, "cannot determine"),
    ({}, Volume(UUID, case_sensitive=True), "expected case_sensitive = true"),
    ({"FilesystemName": "Case-sensitive APFS"}, Volume(UUID, case_sensitive=True), None),
    ({"GlobalPermissionsEnabled": None}, WANT, "owners = unknown"),
    ({"VolumeUUID": "other"}, WANT, "does not identify a volume"),
    ({"GlobalPermissionsEnabled": False}, Volume(UUID), None),  # unset = not checked
])
def test_check_script(fake_mac, changes, want, detail) -> None:
    import os
    import subprocess

    attach(fake_mac, **changes)
    out = subprocess.run(
        ["bash", "-s"], input=build_check_script({"work": want}), capture_output=True, text=True,
        env={**os.environ, "PATH": f"{fake_mac.fakebin}:{os.environ['PATH']}"},
    ).stdout
    ok, got = parse_check_output(out, {"work": want})["work"]
    assert ok is (detail is None), got
    assert detail is None or detail in got


def test_verify_treats_missing_results_as_failure() -> None:
    assert _print_volumes("", {"work": WANT}) is True
    assert _print_volumes("VOL:work:ok:/Volumes/Work\n", {"work": WANT}) is False


def _dirs(tmp_path: Path, *texts: str) -> list[Path]:
    dirs = []
    for i, text in enumerate(texts):
        d = tmp_path / str(i)
        d.mkdir()
        (d / "settings.toml").write_text(text)
        dirs.append(d)
    return dirs


def test_host_dir_supplies_the_uuid(tmp_path: Path) -> None:
    dirs = _dirs(tmp_path, "[volumes.work]\ncase_sensitive = false\nowners = true\n",
                 f'[volumes.work]\nuuid = "{UUID.lower()}"\n')
    assert load_settings(dirs).volumes == {"work": Volume(UUID, False, True)}
    with pytest.raises(click.ClickException, match="has no uuid"):
        load_settings(dirs[:1])


@pytest.mark.parametrize("body, message", [
    (f'[volumes.work]\nuuid = "{UUID}"\ncase_sensitve = true\n', "did you mean 'case_sensitive'"),
    (f'[volumes.work]\nuuid = "{UUID}"\nowners = "yes"\n', "must be a bool"),
    ('[volumes.work]\nuuid = "$(reboot)"\n', "not a valid volume UUID"),
    (f'[volumes.work]\nuuid = "{UUID}"\nmount_point = "Work"\n', "absolute path"),
    (f'[volumes."a b"]\nuuid = "{UUID}"\n', "letters, digits"),
    ("[volumes]\nwork = 1\n", "must be a table"),
])
def test_mistakes_are_errors_not_warnings(tmp_path: Path, body: str, message: str) -> None:
    with pytest.raises(click.ClickException, match=message):
        load_settings(_dirs(tmp_path, body))
