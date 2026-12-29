"""The macOS codename map exists twice; both copies must agree."""

from __future__ import annotations

from pathlib import Path

import pytest

import macstrap.ansible
from macstrap.commands.install_macports import _MACOS_NAME_MAP

yaml = pytest.importorskip("yaml")


def test_maps_agree() -> None:
    path = Path(macstrap.ansible.__file__).parent / "roles/macports/defaults/main.yml"
    assert yaml.safe_load(path.read_text())["macports_macos_name_map"] == _MACOS_NAME_MAP


def test_macos_27() -> None:
    # Official asset: MacPorts-2.12.7-27-GoldenGate.pkg
    assert _MACOS_NAME_MAP["27"] == "GoldenGate"
