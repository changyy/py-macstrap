"""Flutter and the Android SDK on the target, in exactly the declared versions.

Used by `macstrap run` (mobile role) and `macstrap verify`. The work is done by
remote_mobile.py, which runs on the target.
"""

from __future__ import annotations

import json
import shlex
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

JAVA_HOME = "/opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home"


@dataclass
class FlutterSettings:
    version: str | None = None
    path: str | None = None


@dataclass
class AndroidSettings:
    sdk: str | None = None
    packages: list[str] = field(default_factory=list)
    java_home: str = JAVA_HOME
    accept_licenses: bool = False


@dataclass
class MobileSettings:
    flutter: FlutterSettings = field(default_factory=FlutterSettings)
    android: AndroidSettings = field(default_factory=AndroidSettings)

    def config(self) -> dict[str, Any]:
        """What remote_mobile.py needs; empty when nothing is declared."""
        config = {}
        if self.flutter.version:
            config["flutter"] = asdict(self.flutter)
        if self.android.sdk:
            config["android"] = asdict(self.android)
        return config


def remote_source() -> str:
    return (Path(__file__).parent / "remote_mobile.py").read_text()


def build_check_script(mobile: MobileSettings) -> str:
    """Return bash that prints the SDK: lines, or "" if nothing is declared."""
    if not mobile.config():
        return ""
    return (
        f"/usr/bin/python3 - check {shlex.quote(json.dumps(mobile.config()))} <<'MACSTRAP_END'\n"
        f"{remote_source()}MACSTRAP_END\n"
    )


def parse_output(stdout: str, prefix: str = "SDK") -> list[tuple[bool, str, str]]:
    """Return (ok, item, text) for every line; never empty."""
    results = []
    for line in stdout.splitlines():
        parts = line.split(":", 3)
        if len(parts) == 4 and parts[0] == prefix:
            results.append((parts[2] == "ok", parts[1], parts[3]))
    return results or [(False, prefix.lower(), "no result from the check")]
