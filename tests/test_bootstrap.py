"""bootstrap.sh, run with fake system commands so the real Mac is never changed."""

from __future__ import annotations

import os
import pty
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "bootstrap.sh"


class Mac:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.bin = root / "bin"
        self.bin.mkdir()
        self.ssh = root / "ssh-on"
        self.vnc = root / "vnc-on"
        self.power = root / "power"
        self.power.write_text("Battery Power:\n sleep 0\nAC Power:\n displaysleep 10\n sleep 1\n")
        self.log = root / "calls.log"
        self.log.touch()
        fakes = {
            "uname": "echo Darwin",
            "id": 'case "$1" in -u) echo 501;; -un) echo tester;; -Gn) echo "staff admin";; esac',
            "sudo": f'[ "$1" = -n ] && exit 1; '
                    f'[ "$1" = -v ] && {{ echo "sudo -v" >> "{self.log}"; exit 0; }}; exec "$@"',
            "scutil": f'if [ "$1" = --get ]; then cat "{root}/$2"; '
                      f'else echo "scutil $*" >> "{self.log}"; echo "$3" > "{root}/$2"; fi',
            "systemsetup": f'echo "systemsetup $*" >> "{self.log}"; touch "{self.ssh}"',
            "nc": f'case "$*" in *" 22") [ -e "{self.ssh}" ];; '
                  f'*" 5900") [ -e "{self.vnc}" ];; esac',
            "launchctl": f'echo "launchctl $*" >> "{self.log}"',
            "pmset": f'if [ "$1" = -g ]; then cat "{self.power}"; else '
                     f'echo "pmset $*" >> "{self.log}"; '
                     f'printf "AC Power:\\n sleep 0\\n" > "{self.power}"; fi',
            "open": f'echo "open $*" >> "{self.log}"; touch "{self.ssh}" "{self.vnc}"',
            "sleep": "exit 0",
            "dseditgroup": "exit 1",
            "pgrep": "exit 1",
            "sqlite3": "echo 2",
            "route": 'echo "  interface: en0"',
            "ipconfig": "echo 192.0.2.10",
            "ssh-keygen": 'echo "256 SHA256:abc host (ED25519)"',
        }
        for name, body in fakes.items():
            self.fake(name, body)
        for key in ("ComputerName", "LocalHostName"):
            (root / key).write_text("Mac-mini\n")

    def fake(self, name: str, body: str) -> None:
        path = self.bin / name
        path.write_text(f"#!/bin/bash\n{body}\n")
        path.chmod(0o755)

    def run(self, *args: str, script: str | None = None,
            over_ssh: bool = False) -> subprocess.CompletedProcess:
        # Piped on stdin, like `curl ... | bash -s -- NAME`. /usr/sbin is left
        # out of PATH so a missing fake fails instead of reaching the real tool.
        return subprocess.run(
            ["/bin/bash", "-s", "--", *args],
            input=script or SCRIPT.read_text(),
            env={"PATH": f"{self.bin}:/bin:/usr/bin",
                 **({"SSH_CONNECTION": "192.0.2.1 5 192.0.2.10 22"} if over_ssh else {})},
            capture_output=True, text=True, timeout=20,
            start_new_session=True,  # no terminal, so it cannot ask for a hostname
        )

    def run_in_terminal(self, answers: str, **env: str) -> tuple[int, str]:
        """Like `curl ... | bash` typed in Terminal: stdin is the script, /dev/tty the user."""
        pid, tty = pty.fork()
        if pid == 0:
            os.execve("/bin/bash", ["bash", "-c", f'/bin/cat "{SCRIPT}" | /bin/bash'],
                      {"PATH": f"{self.bin}:/bin:/usr/bin", **env})
        os.write(tty, answers.encode())
        output = b""
        try:
            while chunk := os.read(tty, 4096):
                output += chunk
        except OSError:  # Linux reports EOF on a pty this way
            pass
        return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), output.decode()

    def calls(self) -> list[str]:
        """Commands that change something, without the password prompts."""
        return [c for c in self.log.read_text().splitlines() if c != "sudo -v"]


@pytest.fixture
def mac(tmp_path: Path) -> Mac:
    return Mac(tmp_path)


def test_sets_hostname_and_enables_ssh(mac: Mac) -> None:
    r = mac.run("mac-mini-01")
    assert r.returncode == 0, r.stdout + r.stderr
    assert mac.calls() == [
        "scutil --set ComputerName mac-mini-01",
        "scutil --set LocalHostName mac-mini-01",
        "scutil --set HostName mac-mini-01",
        "pmset -c sleep 0",
        "systemsetup -setremotelogin on",
    ]
    assert "ssh tester@mac-mini-01.local 'curl -fsSL https://" in r.stdout
    assert "192.0.2.10" in r.stdout and "SHA256:abc" in r.stdout


@pytest.mark.parametrize("args", [[], ["mac-mini-01"]])
def test_second_run_over_ssh_needs_no_password(mac: Mac, args: list[str]) -> None:
    mac.run("mac-mini-01")
    mac.log.write_text("")
    mac.fake("sudo", f'echo "sudo $*" >> "{mac.log}"; exit 1')
    r = mac.run(*args, over_ssh=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert mac.log.read_text() == ""
    assert "pipx install --include-deps 'macstrap[remote]'" in r.stdout
    assert "macstrap init --dir mac-mini-01 " in r.stdout
    assert "macstrap ssh-auth mac-mini-01.local --user tester" in r.stdout
    assert "macstrap run --dir mac-mini-01 mac-mini-01.local" in r.stdout


def test_change_over_ssh_without_a_terminal_explains(mac: Mac) -> None:
    mac.ssh.touch()
    mac.fake("sudo", "exit 1")
    r = mac.run("mac-mini-02", over_ssh=True)
    assert r.returncode == 1 and "ssh -t" in r.stderr
    assert mac.calls() == []


def test_hostname_is_optional(mac: Mac) -> None:
    r = mac.run()
    assert r.returncode == 0
    assert mac.calls() == ["pmset -c sleep 0", "systemsetup -setremotelogin on"]
    assert "Mac-mini.local" in r.stdout


def test_asks_for_a_hostname(mac: Mac) -> None:
    code, output = mac.run_in_terminal("bad name\nmac-mini-07\n")
    assert code == 0, output
    assert "[Mac-mini]:" in output and "Use only letters" in output
    assert "scutil --set LocalHostName mac-mini-07" in mac.calls()
    assert "ssh tester@mac-mini-07.local" in output


def test_enter_keeps_the_current_hostname(mac: Mac) -> None:
    code, output = mac.run_in_terminal("\n")
    assert code == 0, output
    assert not [c for c in mac.calls() if c.startswith("scutil")]


def test_never_asks_over_ssh(mac: Mac) -> None:
    code, output = mac.run_in_terminal("", SSH_CONNECTION="x")
    assert code == 0 and "for example" not in output


def test_falls_back_to_system_settings(mac: Mac) -> None:
    """Without Full Disk Access systemsetup exits 0 but changes nothing."""
    mac.fake("systemsetup", "exit 0")
    r = mac.run()
    assert r.returncode == 0
    assert "General > Sharing > Remote Login" in r.stdout
    assert mac.calls()[-1].startswith("open x-apple.systempreferences:")


def test_fails_when_ssh_stays_off(mac: Mac) -> None:
    mac.fake("systemsetup", "exit 0")
    mac.fake("open", "exit 0")
    r = mac.run()
    assert r.returncode == 1
    assert "still off" in r.stderr and "ssh-auth" not in r.stdout


@pytest.mark.parametrize("name", ["mac mini", "mini-", "mini.local", "a;b", "x" * 64])
def test_rejects_invalid_hostname(mac: Mac, name: str) -> None:
    r = mac.run(name)
    assert r.returncode == 1 and "Invalid hostname" in r.stderr
    assert mac.calls() == []


@pytest.mark.parametrize("args", [["--vcn"], ["-mini"], ["one", "two"]])
def test_rejects_bad_arguments(mac: Mac, args: list[str]) -> None:
    assert mac.run(*args).returncode == 1
    assert mac.calls() == []


def test_vnc_is_opt_in(mac: Mac) -> None:
    assert "vnc://" not in mac.run("mac-mini-01").stdout
    assert not mac.vnc.exists()
    r = mac.run("--vnc")
    assert r.returncode == 0, r.stdout + r.stderr
    assert mac.vnc.exists()
    # Later runs report it without the option.
    assert "vnc://tester@mac-mini-01.local" in mac.run(over_ssh=True).stdout


def test_vnc_is_only_turned_on_by_hand(mac: Mac) -> None:
    """launchctl opens the port, but macOS then refuses every login."""
    mac.run()
    mac.log.write_text("")
    r = mac.run("--vnc")
    assert r.returncode == 0
    assert "General > Sharing > Screen Sharing" in r.stdout
    assert [c.split()[0] for c in mac.calls()] == ["open"]


@pytest.mark.parametrize("group, pane", [
    ("com.apple.access_ssh", "Remote Login"),
    ("com.apple.access_screensharing", "Screen Sharing"),
])
def test_warns_when_the_account_is_not_allowed(mac: Mac, group: str, pane: str) -> None:
    assert "may not connect" not in mac.run("--vnc").stdout
    mac.fake("dseditgroup", f'[ "$2" = read ] && [ "$3" = {group} ]')
    assert f"'tester' may not connect. Allow it in System Settings > General > Sharing > {pane}." \
        in mac.run("--vnc").stdout


@pytest.mark.parametrize("grants", ["echo 0", "exit 1"])
def test_warns_when_screen_control_is_not_confirmed(mac: Mac, grants: str) -> None:
    assert "not permitted" not in mac.run("--vnc").stdout
    mac.fake("sqlite3", grants)
    assert "not permitted" in mac.run("--vnc").stdout


def test_reports_remote_management(mac: Mac) -> None:
    assert "Remote Management" not in mac.run("--vnc").stdout
    mac.fake("pgrep", "exit 0")
    assert "Remote Management is on" in mac.run("--vnc").stdout


def test_requires_an_administrator(mac: Mac) -> None:
    mac.fake("id", 'case "$1" in -u) echo 502;; -un) echo worker;; -Gn) echo staff;; esac')
    r = mac.run("mac-mini-01")
    assert r.returncode == 1 and "not an administrator" in r.stderr
    assert mac.calls() == []


def test_truncated_download_does_nothing(mac: Mac) -> None:
    text = SCRIPT.read_text()
    mac.run("mac-mini-01", script=text[: text.rindex('main "$@"')])
    assert mac.calls() == []
