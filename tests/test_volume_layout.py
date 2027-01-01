"""The volumes role names disks and creates folders, once, on the right disk only."""

from __future__ import annotations

import os
import plistlib
import subprocess
from pathlib import Path

import click
import pytest

from macstrap.commands.verify import _print_volumes
from macstrap.config import load_settings
from macstrap.volumes import Volume, build_check_script, build_layout_script

UUID = "11111111-2222-3333-4444-555555555555"
WANT = {"work": Volume(UUID, name="Work", directories=["projects", "linux/src"])}


@pytest.fixture
def disk(fake_mac):
    """A fake disk "Old Disk" whose `diskutil rename` really moves the folder."""
    volumes = fake_mac.root / "Volumes"
    (volumes / "Old Disk").mkdir(parents=True)
    state = fake_mac.root / "name"
    state.write_text("Old Disk")
    template = fake_mac.root / "disk.plist"
    template.write_bytes(plistlib.dumps({
        "VolumeUUID": UUID, "VolumeName": "@NAME@", "MountPoint": f"{volumes}/@NAME@",
        "WritableVolume": True, "FilesystemName": "APFS", "GlobalPermissionsEnabled": True}))
    fake_mac._script(fake_mac.fakebin / "diskutil", f'''
if [ "$1" = rename ]; then
  echo "diskutil $*" >> "{fake_mac.log}"
  mv "$2" "$(dirname "$2")/$3" && printf '%s' "$3" > "{state}"
elif [ -f "{state}" ] && [ "$3" = {UUID} ]; then
  sed "s/@NAME@/$(cat "{state}")/" "{template}"
else exit 1; fi''')
    # Like the real one, the exclusion is stored on the folder itself.
    fake_mac._script(fake_mac.fakebin / "tmutil", f'''
if [ "$1" = addexclusion ]; then
  echo "tmutil $*" >> "{fake_mac.log}"
  touch "$2/.excluded"
elif [ -e "$2/.excluded" ]; then echo "[Excluded]  $2"
else echo "[Included]  $2"; fi''')
    fake_mac.volumes = volumes
    fake_mac.unplug = state.unlink
    return fake_mac


def renames(mac) -> list[str]:
    return [c for c in mac.calls() if c.startswith("diskutil")]


def verify(mac, volumes=WANT) -> bool:
    out = subprocess.run(
        ["bash", "-s"], input=build_check_script(volumes) + build_layout_script(volumes),
        capture_output=True, text=True,
        env={**os.environ, "PATH": f"{mac.fakebin}:{os.environ['PATH']}"},
    ).stdout
    return _print_volumes(out, volumes)


def test_renames_and_creates_once_then_only_reports(disk, capsys) -> None:
    (disk.volumes / "Old Disk/keep.txt").write_text("data")
    assert verify(disk) is True
    assert "should be named Work" in " ".join(capsys.readouterr().out.split())

    r = disk.run(volumes=WANT)
    assert r.returncode == 0, r.stdout + r.stderr
    assert renames(disk) == [f"diskutil rename {disk.volumes}/Old Disk Work"]
    assert (disk.volumes / "Work/linux/src").is_dir()
    assert (disk.volumes / "Work/keep.txt").read_text() == "data"
    assert verify(disk) is False

    r = disk.run(volumes=WANT)
    assert r.returncode == 0, r.stdout + r.stderr
    assert len(renames(disk)) == 1
    assert "changed=0" in r.stdout
    assert "work: already named Work" in r.stdout
    assert "work: projects already exists" in r.stdout


def test_check_only_previews(disk) -> None:
    r = disk.run(volumes=WANT, check=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"Would rename {disk.volumes}/Old Disk to Work" in r.stdout
    assert f"Would create {disk.volumes}/Work/projects" in r.stdout
    assert renames(disk) == []
    assert list((disk.volumes / "Old Disk").iterdir()) == []


NO_BACKUP = {"work": Volume(
    UUID, name="Work", directories=["projects", "cache", "old"], no_backup=["cache", "old"])}


def exclusions(mac) -> list[str]:
    return [c for c in mac.calls() if c.startswith("tmutil")]


def test_folders_are_excluded_from_backups_once(disk, capsys) -> None:
    (disk.volumes / "Old Disk/old").mkdir()
    r = disk.run(volumes=NO_BACKUP, check=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"Would exclude {disk.volumes}/Work/cache from Time Machine" in r.stdout
    assert exclusions(disk) == []

    r = disk.run(volumes=NO_BACKUP)
    assert r.returncode == 0, r.stdout + r.stderr
    assert exclusions(disk) == [
        f"tmutil addexclusion {disk.volumes}/Work/{name}" for name in ("cache", "old")]
    assert verify(disk, NO_BACKUP) is False

    r = disk.run(volumes=NO_BACKUP)
    assert "changed=0" in r.stdout
    assert len(exclusions(disk)) == 2

    (disk.volumes / "Work/cache/.excluded").unlink()
    capsys.readouterr()
    assert verify(disk, NO_BACKUP) is True
    assert "cache is not excluded from Time Machine" in " ".join(capsys.readouterr().out.split())


def test_unplugged_disk_is_reported_and_nothing_is_created(disk) -> None:
    disk.unplug()
    r = disk.run(volumes=WANT)
    assert r.returncode != 0
    assert "work: not connected" in r.stdout
    assert renames(disk) == []
    assert not (disk.volumes / "Work").exists()
    assert verify(disk) is True


def test_name_in_use_stops_before_any_change(disk) -> None:
    (disk.volumes / "Work").mkdir()
    r = disk.run(volumes=WANT)
    assert r.returncode != 0
    assert "cannot use the name Work" in r.stdout
    assert renames(disk) == []
    assert list((disk.volumes / "Old Disk").iterdir()) == []


def test_file_in_place_of_a_folder_stops_the_run(disk) -> None:
    (disk.volumes / "Old Disk/projects").write_text("a file")
    r = disk.run(volumes=WANT)
    assert r.returncode != 0
    assert "is not a folder" in r.stdout
    assert renames(disk) == []


def test_change_of_case_only_is_a_rename(disk) -> None:
    r = disk.run(volumes={"work": Volume(UUID, name="old disk")})
    assert r.returncode == 0, r.stdout + r.stderr
    assert len(renames(disk)) == 1


def test_volume_without_a_name_is_left_alone(disk) -> None:
    r = disk.run(volumes={"work": Volume(UUID)})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "work: found at" in r.stdout
    assert "changed=0" in r.stdout


@pytest.mark.parametrize("body, message", [
    ('name = "../x"', "name may only use"),
    ('name = "Work "', "name may only use"),
    ('directories = ["/etc"]', "inside the volume"),
    ('directories = ["a/../../b"]', "inside the volume"),
    ('directories = [1]', "inside the volume"),
    ('directories = "projects"', "must be a list"),
    ('no_backup = ["../a"]', "no_backup must be paths inside the volume"),
    ('directories = ["a"]\nno_backup = ["b"]', "not in directories: b"),
    ('name = "Work"\nmount_point = "/Volumes/Work"', "both name and mount_point"),
    (f'name = "Work"\n[volumes.b]\nuuid = "{UUID}"\nname = "work"', "same name"),
])
def test_mistakes_are_errors(tmp_path: Path, body: str, message: str) -> None:
    (tmp_path / "settings.toml").write_text(f'[volumes.work]\nuuid = "{UUID}"\n{body}\n')
    with pytest.raises(click.ClickException, match=message):
        load_settings([tmp_path])
