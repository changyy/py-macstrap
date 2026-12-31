"""macOS preferences for the SSH user, set with `defaults`.

Used by `macstrap run` (macos role) and `macstrap verify`.
"""

from __future__ import annotations

# [macos] key -> (defaults domain, defaults key)
PREFERENCES: dict[str, tuple[str, str]] = {
    "clock_24h": ("NSGlobalDomain", "AppleICUForce24HourTime"),
    "clock_seconds": ("com.apple.menuextra.clock", "ShowSeconds"),
}


def items(wanted: dict[str, bool]) -> list[dict[str, str]]:
    """Return what the Ansible role needs, with the value `defaults read` would print."""
    return [
        {"name": name, "domain": PREFERENCES[name][0], "key": PREFERENCES[name][1],
         "want": str(int(value))}
        for name, value in wanted.items()
    ]


def build_check_script(wanted: dict[str, bool]) -> str:
    """Return bash that prints MACOS:<name>:<value> lines; the value is empty when unset."""
    return "".join(
        f'echo "MACOS:{i["name"]}:$(defaults read {i["domain"]} {i["key"]} 2>/dev/null)"\n'
        for i in items(wanted)
    )


def parse_check_output(stdout: str, wanted: dict[str, bool]) -> dict[str, bool]:
    """Map each preference to whether it has the wanted value."""
    lines = {line.strip() for line in stdout.splitlines()}
    return {i["name"]: f"MACOS:{i['name']}:{i['want']}" in lines for i in items(wanted)}
