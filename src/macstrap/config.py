"""Load, validate and merge settings.toml files."""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:
    import tomli as tomllib  # Python 3.9 / 3.10 fallback

import click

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

_SECTIONS = ("roles", "server")


@dataclass
class Settings:
    """Settings merged from one or more config dirs."""

    roles: dict[str, bool] = field(default_factory=lambda: dict(ROLE_DEFAULTS))
    server: dict[str, int] = field(default_factory=lambda: dict(SERVER_DEFAULTS))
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
        if key not in _PMSET_KEYS:
            settings.warnings.append(_unknown(path, "[server] key", key, _PMSET_KEYS))
        elif not isinstance(value, int) or value < 0:
            raise click.ClickException(
                f"{path}: [server] {key} must be a non-negative integer or true/false, "
                f"got {value!r}"
            )
        else:
            settings.server[key] = int(value)


def load_settings(config_dirs: list[Path]) -> Settings:
    """Merge settings.toml from each dir in order; later dirs win per key."""
    settings = Settings()
    for config_dir in config_dirs:
        path = config_dir / "settings.toml"
        if not path.exists():
            continue
        try:
            with path.open("rb") as f:
                data = tomllib.load(f)
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
            raise click.ClickException(f"{path}: invalid TOML: {exc}") from exc

        for key in data:
            if key not in _SECTIONS:
                settings.warnings.append(_unknown(path, "section", key, _SECTIONS))
        _merge_roles(path, _table(path, data, "roles"), settings)
        _merge_server(path, _table(path, data, "server"), settings)
    return settings
