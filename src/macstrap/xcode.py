"""The full Xcode on the target, from the .xip file that Apple offers to developers.

Used by `macstrap run` (xcode role) and `macstrap verify`. The file is
downloaded once to this Mac, so the target needs no Apple Account. The rest is
done by remote_xcode.py, which runs there.
"""

from __future__ import annotations

import json
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DOWNLOADS = "https://developer.apple.com/download/all/"
PLATFORMS = ("iOS", "tvOS", "watchOS", "visionOS")


@dataclass
class XcodeSettings:
    version: str | None = None
    source: str | None = None  # a .xip file on this Mac; `run` asks if it is needed
    platforms: list[str] = field(default_factory=list)
    accept_license: bool = False

    def config(self) -> dict[str, Any]:
        """What remote_xcode.py needs; empty when nothing is declared."""
        if not self.version:
            return {}
        return {
            "version": self.version,
            "platforms": self.platforms,
            "app": "/Applications/Xcode.app",
            # On the same disk as `app`, so that an incomplete copy is never visible
            "staging": "/Applications/.macstrap-xcode",
            "record": "/Library/Application Support/macstrap/xcode-version",
        }


def version_command(settings: XcodeSettings) -> str:
    """Prints the version on the target, or nothing."""
    plist = f"{settings.config()['app']}/Contents/version.plist"
    return f"/usr/libexec/PlistBuddy -c 'Print CFBundleShortVersionString' {plist} 2>/dev/null"


def clean_path(text: str) -> Path:
    """A typed path, or one dragged into Terminal, which adds quotes or backslashes."""
    text = text.strip()
    if not Path(text).expanduser().exists():
        try:
            text = " ".join(shlex.split(text))
        except ValueError:
            pass
    return Path(text).expanduser().absolute()


# Runs on this Mac: SOURCE
CHECK_SOURCE = r"""
[ -n "$1" ] \
  || { echo "It needs the .xip file of this version. Download it from $2 and use --xcode-xip"
       exit 1; }
[ -f "$1" ] || { echo "There is no $1 on this Mac. Download it from $2"; exit 1; }
/usr/sbin/pkgutil --check-signature "$1" >/dev/null 2>&1 \
  || { echo "The signature of $1 is not valid. Download it again from $2"; exit 1; }
"""

# Runs on this Mac: SOURCE STAGING SSH...
# xip only expands archives that are signed by Apple.
COPY = r"""
source=$1 staging=$2; shift 2
"$@" "mkdir -p '$staging' && cd '$staging' && cat > Xcode.xip \
  && /usr/bin/xip --expand Xcode.xip && rm Xcode.xip" < "$source"
"""


def remote_source() -> str:
    return (Path(__file__).parent / "remote_xcode.py").read_text()


def build_check_script(settings: XcodeSettings) -> str:
    """Return bash that prints the XCODE: lines, or "" if nothing is declared."""
    if not settings.config():
        return ""
    return (
        f"/usr/bin/python3 - check {shlex.quote(json.dumps(settings.config()))} <<'MACSTRAP_END'\n"
        f"{remote_source()}MACSTRAP_END\n"
    )
