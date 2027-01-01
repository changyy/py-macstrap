"""Check that declared volumes are really mounted, with the expected properties.

Used by `macstrap run` (aborts before anything is installed) and `macstrap verify`.
Checking that /Volumes/<name> exists is not enough: with the disk detached it may
be a plain folder, and writes would silently land on the internal disk.

The volumes role then gives a volume its name and folders, if they are declared.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass, field


@dataclass
class Volume:
    uuid: str
    case_sensitive: bool | None = None  # None = do not check
    owners: bool | None = None
    mount_point: str | None = None
    name: str | None = None
    directories: list[str] = field(default_factory=list)
    no_backup: list[str] = field(default_factory=list)  # subset of directories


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
    || { fail "not connected (no volume with UUID $uuid; is the disk plugged in?)"; return; }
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


# Folder arguments start with "-" if Time Machine must skip them, else with "+".
# Read-only. Prints LAYOUT:<key>:<status>:<text> lines, where status is
#   ok       text says what is already right
#   rename   text is the current mount point
#   mkdir    text is the folder to create, after any rename
#   exclude  text is the folder to keep out of Time Machine, after any mkdir
#   blocked  text says why nothing may be changed
_LAYOUT_FUNCTION = r"""
check_layout() {
  local key="$1" uuid="$2" want="$3" info mount current root arg dir path
  shift 3
  say() { echo "LAYOUT:$key:$1:$2"; }
  get() { printf '%s' "$info" | plutil -extract "$1" raw -o - - 2>/dev/null; }
  info=$(diskutil info -plist "$uuid" 2>/dev/null </dev/null) && mount=$(get MountPoint)
  [ -n "$mount" ] || { say blocked "not connected or not mounted"; return; }
  say ok "found at $mount"
  root="$mount"
  if [ -n "$want" ]; then
    current=$(get VolumeName)
    root="$(dirname "$mount")/$want"
    case "$mount" in
      /|/System/*) say blocked "$mount is a system volume and is never renamed"; return ;;
    esac
    if [ "$mount" = "$root" ] && [ "$current" = "$want" ]; then
      say ok "already named $want"
    elif [ -e "$root" ] && ! [ "$root" -ef "$mount" ]; then
      say blocked "cannot use the name $want: $root is something else"; return
    elif [ "$current" = "$want" ]; then
      say blocked "named $want but mounted at $mount; eject and reconnect the disk"; return
    else
      say rename "$mount"
    fi
  fi
  for arg in "$@"; do
    dir="${arg#?}"
    path="$mount/$dir"
    if [ -d "$path" ]; then say ok "$dir already exists"
    elif [ -e "$path" ] || [ -L "$path" ]; then say blocked "$path is not a folder"; continue
    elif ! [ -w "$mount" ]; then
      say blocked "$(id -un) cannot write to $mount; run: sudo chown $(id -un):staff '$mount'"
      return
    else say mkdir "$root/$dir"
    fi
    case "$arg" in
      -*)
        case "$(tmutil isexcluded "$path" 2>/dev/null </dev/null)" in
          "[Excluded]"*) say ok "$dir is not backed up by Time Machine" ;;
          *) say exclude "$root/$dir" ;;
        esac ;;
    esac
  done
}
"""


def build_layout_script(volumes: dict[str, Volume]) -> str:
    """Return a bash script that compares names and folders, or "" without volumes."""
    if not volumes:
        return ""
    lines = [_LAYOUT_FUNCTION]
    for key, v in volumes.items():
        folders = [("-" if d in v.no_backup else "+") + d for d in v.directories]
        args = (key, v.uuid, v.name or "", *folders)
        lines.append("check_layout " + " ".join(shlex.quote(a) for a in args))
    return "\n".join(lines) + "\n"


def parse_layout_output(
    stdout: str, volumes: dict[str, Volume]
) -> dict[str, list[tuple[bool, str]]]:
    """Map each volume to (ok, detail) for its declared name and folders."""
    results: dict[str, list[tuple[bool, str]]] = {key: [] for key in volumes}
    for line in stdout.splitlines():
        parts = line.split(":", 3)
        if len(parts) != 4 or parts[0] != "LAYOUT" or parts[1] not in results:
            continue
        _, key, status, text = parts
        if status == "rename":
            text = f"mounted at {text}, should be named {volumes[key].name}"
        elif status == "mkdir":
            text = f"{text} does not exist"
        elif status == "exclude":
            text = f"{text} is not excluded from Time Machine"
        results[key].append((status == "ok", text))
    for key, found in results.items():
        if not found:
            found.append((False, "no result from the check"))
    return results
