"""Bundled SSH options: trust new hosts, refuse hosts whose key changed."""

from __future__ import annotations

import configparser
from pathlib import Path

import macstrap.ansible


def test_changed_host_keys_are_rejected() -> None:
    cfg = configparser.ConfigParser()
    cfg.read(Path(macstrap.ansible.__file__).parent / "ansible.cfg")
    args = cfg["ssh_connection"]["ssh_args"]
    assert "StrictHostKeyChecking=accept-new" in args
    assert not cfg.has_option("defaults", "host_key_checking")
