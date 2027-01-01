"""Load, validate and merge settings.toml files."""

from __future__ import annotations

import difflib
import fnmatch
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:
    import tomli as tomllib  # Python 3.9 / 3.10 fallback

import click

from macstrap.gitsetup import GitSettings
from macstrap.macos import PREFERENCES
from macstrap.mobile import MobileSettings
from macstrap.volumes import Volume
from macstrap.xcode import DOWNLOADS, PLATFORMS, XcodeSettings

ROLE_DEFAULTS: dict[str, bool] = {
    "macports":  False,
    "homebrew":  True,
    "nvm":       False,
    "openjdk":   False,
    "docker":    False,
    "appstore":  True,
    "scripts":   True,
    "shell":     True,
    "pip":       True,
    "server":    False,
    "cloudflared": False,
}

# pmset values applied by the server role and `local setup-server-mode`.
SERVER_DEFAULTS: dict[str, int] = {
    "sleep":        0,
    "displaysleep": 0,
    "disksleep":    0,
    "autorestart":  1,
    "womp":         1,
}

_PMSET_KEYS = (
    *SERVER_DEFAULTS,
    "autorestartatconnect", "lowpowermode", "powernap", "standby", "tcpkeepalive", "ttyskeepawake",
)

_VOLUME_KEYS: dict[str, type] = {
    "uuid":           str,
    "case_sensitive": bool,
    "owners":         bool,
    "mount_point":    str,
    "name":           str,
    "directories":    list,
    "no_backup":      list,
}
_VOLUME_NAME = re.compile(r"[A-Za-z0-9]([A-Za-z0-9 ._-]*[A-Za-z0-9_-])?")
_UUID = re.compile(r"[0-9A-F]{8}(-[0-9A-F]{4}){3}-[0-9A-F]{12}")

_HOSTNAME = re.compile(r"([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")

_SECTIONS = ("roles", "server", "volumes", "cloudflared", "macos", "git", "flutter",
             "android", "xcode", "secrets")


@dataclass
class SecretSettings:
    """Names of vault items; never values."""

    vault: Path | None = None
    keychain: list[str] = field(default_factory=list)
    files: dict[str, str] = field(default_factory=dict)  # name → path on the target


@dataclass
class Settings:
    """Settings merged from one or more config dirs."""

    roles: dict[str, bool] = field(default_factory=lambda: dict(ROLE_DEFAULTS))
    server: dict[str, int] = field(default_factory=lambda: dict(SERVER_DEFAULTS))
    automount: bool = False  # mount external disks without a desktop login
    volumes: dict[str, Volume] = field(default_factory=dict)
    tunnel_hostname: str | None = None
    macos: dict[str, bool] = field(default_factory=dict)  # only what is declared
    git: GitSettings = field(default_factory=GitSettings)
    mobile: MobileSettings = field(default_factory=MobileSettings)
    xcode: XcodeSettings = field(default_factory=XcodeSettings)
    secrets: SecretSettings = field(default_factory=SecretSettings)
    warnings: list[str] = field(default_factory=list)


def _unknown(path: Path, what: str, key: str, known: Any) -> str:
    match = difflib.get_close_matches(key, list(known), n=1)
    hint = f" (did you mean '{match[0]}'?)" if match else ""
    return f"{path}: unknown {what} '{key}' ignored{hint}"


def _table(path: Path, data: dict[str, Any], name: str) -> dict[str, Any]:
    value = data.get(name, {})
    if not isinstance(value, dict):
        raise click.ClickException(f"{path}: [{name}] must be a table")
    return value


def _merge_roles(path: Path, table: dict[str, Any], settings: Settings) -> None:
    for key, value in table.items():
        if key not in ROLE_DEFAULTS:
            settings.warnings.append(_unknown(path, "role", key, ROLE_DEFAULTS))
        elif not isinstance(value, bool):
            raise click.ClickException(
                f"{path}: [roles] {key} must be true or false, got {value!r}"
            )
        else:
            settings.roles[key] = value


def _merge_server(path: Path, table: dict[str, Any], settings: Settings) -> None:
    for key, value in table.items():
        if key == "automount":
            if not isinstance(value, bool):
                raise click.ClickException(
                    f"{path}: [server] automount must be true or false, got {value!r}"
                )
            settings.automount = value
        elif key not in _PMSET_KEYS:
            known = (*_PMSET_KEYS, "automount")
            settings.warnings.append(_unknown(path, "[server] key", key, known))
        elif not isinstance(value, int) or value < 0:
            raise click.ClickException(
                f"{path}: [server] {key} must be a non-negative integer or true/false, "
                f"got {value!r}"
            )
        else:
            settings.server[key] = int(value)


def _merge_macos(path: Path, table: dict[str, Any], settings: Settings) -> None:
    for key, value in table.items():
        if key not in PREFERENCES:
            settings.warnings.append(_unknown(path, "[macos] key", key, PREFERENCES))
        elif not isinstance(value, bool):
            raise click.ClickException(
                f"{path}: [macos] {key} must be true or false, got {value!r}"
            )
        else:
            settings.macos[key] = value


def _merge_volumes(path: Path, table: dict[str, Any], merged: dict[str, dict[str, Any]]) -> None:
    # Everything here is an error, not a warning: ignoring a mistyped key would
    # quietly weaken the check that protects the internal disk.
    for name, values in table.items():
        where = f"{path}: [volumes.{name}]"
        if not isinstance(values, dict):
            raise click.ClickException(f"{where} must be a table")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
            raise click.ClickException(f"{where} name may only use letters, digits, - and _")
        for key, value in values.items():
            if key not in _VOLUME_KEYS:
                message = _unknown(path, f"[volumes.{name}] key", key, _VOLUME_KEYS)
                raise click.ClickException(message.replace(" ignored", ""))
            if not isinstance(value, _VOLUME_KEYS[key]):
                raise click.ClickException(
                    f"{where} {key} must be a {_VOLUME_KEYS[key].__name__}, got {value!r}"
                )
        values = dict(values)
        if "uuid" in values:
            values["uuid"] = values["uuid"].upper()
            if not _UUID.fullmatch(values["uuid"]):
                raise click.ClickException(f"{where} uuid is not a valid volume UUID")
        mount = values.get("mount_point")
        if mount is not None and not (mount.startswith("/") and mount.isprintable()):
            raise click.ClickException(f"{where} mount_point must be an absolute path")
        if "name" in values and not _VOLUME_NAME.fullmatch(values["name"]):
            raise click.ClickException(
                f"{where} name may only use letters, digits, spaces, '.', '-' and '_'"
            )
        for key, directory in [
            (key, d) for key in ("directories", "no_backup") for d in values.get(key, [])
        ]:
            if not _is_relative_dir(directory):
                raise click.ClickException(
                    f"{where} {key} must be paths inside the volume such as "
                    f"'projects', got {directory!r}"
                )
        merged.setdefault(name, {}).update(values)


def _is_relative_dir(value: Any) -> bool:
    return (
        isinstance(value, str) and value.isprintable() and ":" not in value
        and all(part not in ("", ".", "..") for part in value.split("/"))
    )


def _check_volume_names(volumes: dict[str, dict[str, Any]]) -> None:
    seen: dict[str, str] = {}
    for key, values in volumes.items():
        name = values.get("name")
        if name is None:
            continue
        if "mount_point" in values:
            raise click.ClickException(
                f"[volumes.{key}] sets both name and mount_point. Keep only name; "
                "the volume is then mounted at /Volumes/<name>"
            )
        # /Volumes is not case-sensitive
        other = seen.setdefault(name.casefold(), key)
        if other != key:
            raise click.ClickException(f"[volumes.{key}] and [volumes.{other}] have the same name")


def _merge_cloudflared(path: Path, table: dict[str, Any], settings: Settings) -> None:
    for key, value in table.items():
        if key != "hostname":
            settings.warnings.append(_unknown(path, "[cloudflared] key", key, ("hostname",)))
            continue
        name = value.lower() if isinstance(value, str) else ""
        if len(name) > 253 or not _HOSTNAME.fullmatch(name):
            raise click.ClickException(
                f"{path}: [cloudflared] hostname must be a full name such as "
                f"mini-01.home.example.com, got {value!r}"
            )
        if name.endswith(".local"):
            raise click.ClickException(
                f"{path}: [cloudflared] hostname cannot end in .local, which macOS looks up "
                "on the local network"
            )
        settings.tunnel_hostname = name


def _merge_secrets(path: Path, table: dict[str, Any], merged: SecretSettings) -> list[str]:
    """Merge [secrets] and return warnings. Lists are combined, later files win per name."""
    notes = []
    for key, value in table.items():
        if key == "vault":
            if not isinstance(value, str) or not value:
                raise click.ClickException(f"{path}: [secrets] vault must be a path")
            merged.vault = path.parent / Path(value).expanduser()
        elif key == "keychain":
            if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
                raise click.ClickException(f"{path}: [secrets] keychain must be a list of names")
            merged.keychain += [v for v in value if v not in merged.keychain]
        elif key == "files":
            for name, dest in _table(path, table, "files").items():
                if not (isinstance(dest, str) and dest.startswith(("/", "~/"))
                        and _is_relative_dir(dest.lstrip("~")[1:])):
                    raise click.ClickException(
                        f"{path}: [secrets.files] {name} must be a path on the target such as "
                        f"'~/.ssh/example_key', got {dest!r}"
                    )
                merged.files[name] = dest
        else:
            notes.append(_unknown(path, "[secrets] key", key, ("vault", "keychain", "files")))
    return notes


_GIT_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*")


def _merge_git(path: Path, table: dict[str, Any], settings: Settings) -> None:
    for key, value in table.items():
        if key not in vars(settings.git):
            settings.warnings.append(_unknown(path, "[git] key", key, vars(settings.git)))
            continue
        if key == "protect_branches":
            if not isinstance(value, list) or not all(
                isinstance(v, str) and _GIT_BRANCH.fullmatch(v) for v in value
            ):
                raise click.ClickException(
                    f"{path}: [git] protect_branches must be a list of branch names, got {value!r}"
                )
        elif not (isinstance(value, str) and value.strip() == value and value.isprintable()
                  and value):
            raise click.ClickException(f"{path}: [git] {key} must be text, got {value!r}")
        setattr(settings.git, key, value)


_FLUTTER_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
_ANDROID_PACKAGE = re.compile(r"[a-z][a-z-]*(;[A-Za-z0-9._-]+)*")
_TARGET_PATH = re.compile(r"(~|/[A-Za-z0-9@._-]+)(/[A-Za-z0-9@._-]+)+")  # also used in PATH


def _is_target_path(value: Any) -> bool:
    return isinstance(value, str) and bool(_TARGET_PATH.fullmatch(value)) and not (
        {".", ".."} & set(value.split("/"))
    )


def _merge_flutter(path: Path, table: dict[str, Any], settings: Settings) -> None:
    flutter = settings.mobile.flutter
    for key, value in table.items():
        if key not in vars(flutter):
            settings.warnings.append(_unknown(path, "[flutter] key", key, vars(flutter)))
            continue
        if key == "version" and not (
            isinstance(value, str) and _FLUTTER_VERSION.fullmatch(value)
        ):
            raise click.ClickException(
                f"{path}: [flutter] version must be a stable release such as '3.47.6', "
                f"got {value!r}"
            )
        if key == "path" and not _is_target_path(value):
            raise click.ClickException(
                f"{path}: [flutter] path must be a path on the target without spaces, such as "
                f"'~/flutter', got {value!r}"
            )
        setattr(flutter, key, value)


def _merge_android(path: Path, table: dict[str, Any], settings: Settings) -> None:
    android = settings.mobile.android
    for key, value in table.items():
        if key not in vars(android):
            settings.warnings.append(_unknown(path, "[android] key", key, vars(android)))
            continue
        if key in ("sdk", "java_home") and not _is_target_path(value):
            raise click.ClickException(
                f"{path}: [android] {key} must be a path on the target without spaces, such as "
                f"'~/Library/Android/sdk', got {value!r}"
            )
        if key == "accept_licenses" and not isinstance(value, bool):
            raise click.ClickException(
                f"{path}: [android] accept_licenses must be true or false, got {value!r}"
            )
        if key == "packages" and not (isinstance(value, list) and all(
            isinstance(v, str) and _ANDROID_PACKAGE.fullmatch(v) for v in value
        )):
            raise click.ClickException(
                f"{path}: [android] packages must be a list of sdkmanager names such as "
                f"'platforms;android-36', got {value!r}"
            )
        setattr(android, key, value)


_XCODE_VERSION = re.compile(r"[0-9]+(\.[0-9]+){1,2}")


def _merge_xcode(path: Path, table: dict[str, Any], settings: Settings) -> None:
    xcode = settings.xcode
    for key, value in table.items():
        if key not in vars(xcode):
            settings.warnings.append(_unknown(path, "[xcode] key", key, vars(xcode)))
            continue
        if key == "version" and not (isinstance(value, str) and _XCODE_VERSION.fullmatch(value)):
            raise click.ClickException(
                f"{path}: [xcode] version must be a string such as '27.3', got {value!r}"
            )
        if key == "source":
            if not (isinstance(value, str) and value.startswith(("/", "~/"))
                    and value.endswith(".xip")):
                raise click.ClickException(
                    f"{path}: [xcode] source must be the path of a .xip file on this Mac, "
                    f"downloaded from {DOWNLOADS}, got {value!r}"
                )
            value = str(Path(value).expanduser())
        if key == "platforms" and not (
            isinstance(value, list) and all(v in PLATFORMS for v in value)
        ):
            raise click.ClickException(
                f"{path}: [xcode] platforms must be a list of {', '.join(PLATFORMS)}, "
                f"got {value!r}"
            )
        if key == "accept_license" and not isinstance(value, bool):
            raise click.ClickException(
                f"{path}: [xcode] accept_license must be true or false, got {value!r}"
            )
        setattr(xcode, key, value)


def _check_xcode(xcode: XcodeSettings) -> None:
    if not xcode.version:
        if xcode.platforms or xcode.accept_license or xcode.source:
            raise click.ClickException("[xcode] needs version")
    elif not xcode.accept_license:
        raise click.ClickException(
            "Installing Xcode accepts Apple's license. Read it at\n"
            "https://www.apple.com/legal/sla/docs/xcode.pdf and then set in [xcode]:\n\n"
            "  accept_license = true"
        )


def _check_mobile(mobile: MobileSettings) -> None:
    if bool(mobile.flutter.version) != bool(mobile.flutter.path):
        raise click.ClickException("[flutter] needs both version and path")
    android = mobile.android
    if not android.sdk and (android.packages or android.accept_licenses):
        raise click.ClickException("[android] needs sdk, the folder for the Android SDK")
    if android.packages and not android.accept_licenses:
        raise click.ClickException(
            "Installing Android packages accepts Google's licenses. Read them at\n"
            "https://developer.android.com/studio/terms and then set in [android]:\n\n"
            "  accept_licenses = true"
        )


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as f:
            return tomllib.load(f)
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise click.ClickException(f"{path}: invalid TOML: {exc}") from exc


def load_secrets(path: Path) -> SecretSettings:
    """Read only [secrets] of one settings.toml."""
    merged = SecretSettings()
    _merge_secrets(path, _table(path, _read_toml(path), "secrets"), merged)
    return merged


def load_settings(config_dirs: list[Path]) -> Settings:
    """Merge settings.toml from each dir in order; later dirs win per key."""
    settings = Settings()
    volumes: dict[str, dict[str, Any]] = {}
    for config_dir in config_dirs:
        path = config_dir / "settings.toml"
        if not path.exists():
            continue
        data = _read_toml(path)
        for key in data:
            if key not in _SECTIONS:
                settings.warnings.append(_unknown(path, "section", key, _SECTIONS))
        _merge_roles(path, _table(path, data, "roles"), settings)
        _merge_server(path, _table(path, data, "server"), settings)
        _merge_volumes(path, _table(path, data, "volumes"), volumes)
        _merge_macos(path, _table(path, data, "macos"), settings)
        _merge_git(path, _table(path, data, "git"), settings)
        _merge_flutter(path, _table(path, data, "flutter"), settings)
        _merge_android(path, _table(path, data, "android"), settings)
        _merge_xcode(path, _table(path, data, "xcode"), settings)
        _merge_cloudflared(path, _table(path, data, "cloudflared"), settings)
        settings.warnings += _merge_secrets(
            path, _table(path, data, "secrets"), settings.secrets
        )

    dests = list(settings.secrets.files.values())
    for dest in dests:
        if dests.count(dest) > 1:
            raise click.ClickException(f"[secrets.files] uses {dest} more than once")
    token = settings.git.github_token
    if token and not any(fnmatch.fnmatchcase(token, p) for p in settings.secrets.keychain):
        raise click.ClickException(
            f"[git] github_token = '{token}' is not sent to this Mac. Add it to [secrets]:\n\n"
            f'  [secrets]\n  keychain = ["{token}"]'
        )
    _check_mobile(settings.mobile)
    _check_xcode(settings.xcode)
    _check_volume_names(volumes)
    for name, values in volumes.items():
        if "uuid" not in values:
            raise click.ClickException(
                f"[volumes.{name}] has no uuid. Set it in this machine's config dir; find it with: "
                "diskutil info /Volumes/<name> | grep 'Volume UUID'"
            )
        unlisted = set(values.get("no_backup", [])) - set(values.get("directories", []))
        if unlisted:
            raise click.ClickException(
                f"[volumes.{name}] no_backup has folders that are not in directories: "
                + ", ".join(sorted(unlisted))
            )
        settings.volumes[name] = Volume(**values)
    if settings.roles["cloudflared"] and not settings.tunnel_hostname:
        raise click.ClickException(
            "The cloudflared role needs a name. Set it in this machine's config dir:\n\n"
            '  [cloudflared]\n  hostname = "mini-01.home.example.com"'
        )
    return settings
