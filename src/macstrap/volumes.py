"""Check that declared volumes are really mounted, with the expected properties.

Used by `macstrap run` (aborts before anything is installed) and `macstrap verify`.
Checking that /Volumes/<name> exists is not enough: with the disk detached it may
be a plain folder, and writes would silently land on the internal disk.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass


@dataclass
class Volume:
    uuid: str
    case_sensitive: bool | None = None  # None = do not check
    owners: bool | None = None
    mount_point: str | None = None


# Read-only. Prints one line per volume: VOL:<name>:ok|fail:<detail>
# Needs only bash, diskutil and plutil, so it works before Xcode CLT is installed.
_CHECK_FUNCTION = r"""
check_volume() {
  local name="$1" uuid="$2" want_case="$3" want_owners="$4" want_mount="$5"
  local info mount fs case=false owners
  fail() { echo "VOL:$name:fail:$1"; }
  get() {
    local v
    v=$(printf '%s' "$info" | plutil -extract "$1" raw -o - - 2>/dev/null) && printf '%s' "$v"
  }
  info=$(diskutil info -plist "$uuid" 2>/dev/null </dev/null) \
    || { fail "not connected (no volume with UUID $uuid)"; return; }
  [ "$(get VolumeUUID)" = "$uuid" ] || { fail "UUID $uuid does not identify a volume"; return; }
  mount=$(get MountPoint)
  [ -n "$mount" ] || { fail "connected but not mounted"; return; }
  if [ -n "$want_mount" ] && [ "$mount" != "$want_mount" ]; then
    fail "mounted at $mount, expected $want_mount"; return
  fi
  [ "$(get WritableVolume)" = true ] || { fail "$mount is read-only"; return; }
  if [ -n "$want_case" ]; then
    fs=$(get FilesystemName)
    [ -n "$fs" ] || { fail "cannot determine the file system of $mount"; return; }
    case "$fs" in *[Cc]ase-sensitive*) case=true ;; esac
    [ "$case" = "$want_case" ] \
      || { fail "$mount is $fs, expected case_sensitive = $want_case"; return; }
  fi
  if [ -n "$want_owners" ]; then
    owners=$(get GlobalPermissionsEnabled)
    [ "$owners" = "$want_owners" ] \
      || { fail "$mount has owners = ${owners:-unknown}, expected $want_owners"; return; }
  fi
  echo "VOL:$name:ok:$mount"
}
"""


def _flag(value: bool | None) -> str:
    return "" if value is None else str(value).lower()


def build_check_script(volumes: dict[str, Volume]) -> str:
    """Return a bash script that checks every volume, or "" if there are none."""
    if not volumes:
        return ""
    lines = [_CHECK_FUNCTION]
    for name, v in volumes.items():
        args = (name, v.uuid, _flag(v.case_sensitive), _flag(v.owners), v.mount_point or "")
        lines.append("check_volume " + " ".join(shlex.quote(a) for a in args))
    return "\n".join(lines) + "\n"


def parse_check_output(stdout: str, volumes: dict[str, Volume]) -> dict[str, tuple[bool, str]]:
    """Map each volume to (ok, detail). Volumes without a result count as failed."""
    results = {name: (False, "no result from the check") for name in volumes}
    for line in stdout.splitlines():
        parts = line.strip().split(":", 3)
        if len(parts) == 4 and parts[0] == "VOL" and parts[1] in results:
            results[parts[1]] = (parts[2] == "ok", parts[3])
    return results
