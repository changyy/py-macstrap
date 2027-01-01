"""Shared fixtures: run the bundled playbook locally against a fake Mac."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from macstrap.commands.run import _build_workspace
from macstrap.config import ROLE_DEFAULTS
from macstrap.gitsetup import GitSettings
from macstrap.mobile import MobileSettings
from macstrap.xcode import XcodeSettings

# Stand-in for community.general.homebrew / homebrew_cask. Records every call
# and fails for any package whose name starts with "broken".
_FAKE_BREW_MODULE = """\
import os
from ansible.module_utils.basic import AnsibleModule

def main():
    m = AnsibleModule(
        argument_spec=dict(
            name=dict(type="str"), state=dict(type="str"), path=dict(type="str"),
            accept_external_apps=dict(type="bool"),
        ),
        supports_check_mode=True,
    )
    if not os.path.exists(os.path.join({prefix!r}, "bin", "brew")):
        m.fail_json(msg="Unable to locate homebrew executable.")
    name = m.params["name"]
    if not m.check_mode:
        with open({log!r}, "a") as f:
            f.write("{kind} " + name + chr(10))
    if name.startswith("broken"):
        m.fail_json(msg="install failed: " + name)
    m.exit_json(changed=True)

main()
"""


class FakeMac:
    """A throwaway HOME, Homebrew prefix and sudoers.d under tmp_path."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.home = root / "home"
        self.prefix = root / "homebrew"
        self.sudoers = root / "sudoers.d"
        self.clt_git = root / "clt-git"
        self.log = root / "calls.log"
        self.fakebin = root / "fakebin"
        for d in (self.home, self.prefix / "bin", self.sudoers, self.fakebin):
            d.mkdir(parents=True)
        self.clt_git.touch()
        self.log.touch()
        # Safety net: tests must never download or run a real installer.
        self._script(self.fakebin / "curl", f'echo "curl $*" >> "{self.log}"; exit 1')

        self.set_vnc(port_open=False)

        modules = root / "collections/ansible_collections/community/general/plugins/modules"
        modules.mkdir(parents=True)
        for kind in ("homebrew", "homebrew_cask"):
            (modules / f"{kind}.py").write_text(
                _FAKE_BREW_MODULE.replace("{prefix!r}", repr(str(self.prefix)))
                .replace("{log!r}", repr(str(self.log)))
                .replace("{kind}", kind)
            )

    @staticmethod
    def _script(path: Path, body: str) -> None:
        path.write_text(f"#!/bin/bash\n{body}\n")
        path.chmod(0o755)

    def set_vnc(self, port_open: bool, grants: str = "", managed: bool = False) -> None:
        self._script(self.fakebin / "nc", f"exit {int(not port_open)}")
        self._script(self.fakebin / "sqlite3", f"echo '{grants}'")
        self._script(self.fakebin / "pgrep", f"exit {int(not managed)}")

    def install_brew(self) -> None:
        self._script(self.prefix / "bin/brew", "exit 0")

    def install_mas(self, install_rc: int = 0) -> None:
        self._script(
            self.prefix / "bin/mas",
            f'echo "mas $*" >> "{self.log}"; [ "$1" = install ] && exit {install_rc}; exit 0',
        )

    def set_pmset(self, custom: str, honour: bool = True) -> None:
        """Fake pmset: -g prints `custom`; -a edits it unless honour is False."""
        state = self.root / "pmset.txt"
        state.write_text(custom)
        apply = f"sed -i '' -E \"s/^( $2 +).*/\\1$3/\" '{state}'" if honour else ":"
        self._script(
            self.fakebin / "pmset",
            f'if [ "$1" = -g ]; then cat "{state}"; '
            f'else echo "pmset $*" >> "{self.log}"; {apply}; fi',
        )

    def calls(self) -> list[str]:
        return self.log.read_text().splitlines()

    def run(self, *, check: bool = False, roles: dict | None = None,
            extra: dict | None = None, server: dict | None = None,
            volumes: dict | None = None, tunnel_hostname: str | None = None,
            tunnel_token: str | None = None, automount: bool = False,
            macos: dict | None = None, git: GitSettings | None = None,
            mobile: MobileSettings | None = None,
            xcode: XcodeSettings | None = None,
            **packages: list) -> subprocess.CompletedProcess:
        ws = self.root / "workspace"
        shutil.rmtree(ws, ignore_errors=True)
        ws.mkdir()
        settings = dict.fromkeys(ROLE_DEFAULTS, False)
        settings.update(roles or {})
        _build_workspace(ws, "fakemac", "tester", packages, settings, "unused",
                         server=server, volumes=volumes,
                         tunnel_hostname=tunnel_hostname, tunnel_token=tunnel_token,
                         automount=automount, macos=macos, git=git,
                         mobile_settings=mobile, xcode_settings=xcode)

        variables = {
            "ansible_connection": "local",
            "ansible_become": False,
            "ansible_python_interpreter": sys.executable,
            "homebrew_prefix": str(self.prefix),
            "macstrap_sudoers_dir": str(self.sudoers),
            "xcode_clt_git": str(self.clt_git),
            **(extra or {}),
        }
        cmd = ["ansible-playbook", "playbook.yml", "-i", "inventory/hosts.ini",
               "-e", json.dumps(variables)]
        if check:
            cmd.append("--check")
        env = {
            **{k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "XDG_"))},
            "HOME": str(self.home),
            "PATH": f"{self.fakebin}:{Path(sys.executable).parent}:{os.environ['PATH']}",
            "ANSIBLE_COLLECTIONS_PATH": str(self.root / "collections"),
            "ANSIBLE_NOCOLOR": "1",
        }
        return subprocess.run(cmd, cwd=ws, env=env, capture_output=True, text=True)


@pytest.fixture
def fake_mac(tmp_path: Path) -> FakeMac:
    pytest.importorskip("ansible")
    if sys.platform != "darwin":
        pytest.skip("the playbook targets macOS")
    return FakeMac(tmp_path)
