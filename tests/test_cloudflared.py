"""Cloudflare Tunnel: settings, token handling, role and health check."""

from __future__ import annotations

import base64
import json
import stat
import subprocess
from pathlib import Path

import click
import pytest
from click.testing import CliRunner

from macstrap import tunnel
from macstrap.commands import run as run_mod
from macstrap.commands.verify import _print_tunnel
from macstrap.config import load_settings

NAME = "mini-01.home.example.com"
TOKEN = base64.b64encode(json.dumps({"a": "acc", "t": "tun", "s": "sec"}).encode()).decode()


# ── Settings ───────────────────────────────────────────────────────────────

def settings(tmp_path: Path, text: str):
    (tmp_path / "settings.toml").write_text(text)
    return load_settings([tmp_path])


def test_role_is_off_by_default(tmp_path: Path) -> None:
    s = settings(tmp_path, "")
    assert s.roles["cloudflared"] is False
    assert s.tunnel_hostname is None


def test_role_needs_a_hostname(tmp_path: Path) -> None:
    with pytest.raises(click.ClickException, match="needs a name"):
        settings(tmp_path, "[roles]\ncloudflared = true\n")
    s = settings(tmp_path, f'[roles]\ncloudflared = true\n[cloudflared]\nhostname = "{NAME}"\n')
    assert s.tunnel_hostname == NAME


@pytest.mark.parametrize("value", ['"mini"', '"mini.local"', '"a b.example.com"', '"-a.b"', "1",
                                   '"x.example.com/1.2.3.4"'])
def test_bad_hostnames_are_rejected(tmp_path: Path, value: str) -> None:
    with pytest.raises(click.ClickException, match="hostname"):
        settings(tmp_path, f"[cloudflared]\nhostname = {value}\n")


# ── Token ──────────────────────────────────────────────────────────────────

def test_token_is_found_in_a_pasted_command() -> None:
    assert tunnel.parse_token(TOKEN) == TOKEN
    assert tunnel.parse_token(f"sudo cloudflared service install {TOKEN}\n") == TOKEN
    assert tunnel.parse_token("eyJhbGciOiJIUzI1NiJ9") is None
    assert tunnel.parse_token("hello") is None


def ask(monkeypatch, returncode: int, text: str = ""):
    monkeypatch.delenv(tunnel.TOKEN_ENV, raising=False)
    monkeypatch.setattr(run_mod.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, returncode, "", ""))
    seen = []

    @click.command()
    def cmd() -> None:
        seen.append(run_mod._get_tunnel_token("h", "u"))

    result = CliRunner().invoke(cmd, input=text)
    return result, seen


@pytest.mark.parametrize("returncode", [0, 255])
def test_no_question_when_installed_or_unreachable(monkeypatch, returncode: int) -> None:
    result, seen = ask(monkeypatch, returncode)
    assert result.exit_code == 0 and seen == [None]


def test_asks_once_without_showing_the_token(monkeypatch) -> None:
    result, seen = ask(monkeypatch, 1, TOKEN + "\n")
    assert seen == [TOKEN]
    assert TOKEN not in result.output


def test_wrong_token_stops_before_any_change(monkeypatch) -> None:
    result, seen = ask(monkeypatch, 1, "eyJwrong\n")
    assert result.exit_code == 1 and seen == []
    assert "eyJwrong" not in result.output


def test_token_from_environment(monkeypatch) -> None:
    monkeypatch.setenv(tunnel.TOKEN_ENV, TOKEN)
    assert run_mod._get_tunnel_token("h", "u") == TOKEN
    monkeypatch.setenv(tunnel.TOKEN_ENV, "nope")
    with pytest.raises(click.ClickException, match="is not a Cloudflare"):
        run_mod._get_tunnel_token("h", "u")


# ── Role ───────────────────────────────────────────────────────────────────

@pytest.fixture
def mac(fake_mac):
    """A fake Mac whose tunnel comes up as soon as launchd loads it."""
    fake_mac.daemons = fake_mac.root / "LaunchDaemons"
    fake_mac.support = fake_mac.root / "Application Support/com.cloudflare.cloudflared"
    fake_mac.dns = fake_mac.prefix / "etc/dnsmasq.d"
    fake_mac.daemons.mkdir()
    fake_mac.dns.mkdir(parents=True)
    bins, log, up = fake_mac.fakebin, fake_mac.log, fake_mac.root / "up"
    fake_mac.up = up
    fake_mac._script(
        fake_mac.prefix / "bin/brew",
        f'echo "brew $*" >> "{log}"; touch "{fake_mac.daemons}/sh.brew.dnsmasq.plist"',
    )
    fake_mac._script(bins / "launchctl",
                     f'echo "launchctl $1" >> "{log}"; '
                     f'[ "$1" = bootstrap ] && touch "{up}"; exit 0')
    fake_mac._script(bins / "networksetup",
                     "printf 'Hardware Port: Ethernet\\nDevice: en0\\nHardware Port: Wi-Fi\\n"
                     "Device: en1\\nHardware Port: Thunderbolt Bridge\\nDevice: bridge0\\n'")
    fake_mac._script(bins / "curl", f"[ -f \"{up}\" ] && echo '{{\"readyConnections\":4}}'")
    fake_mac._script(bins / "dig", "echo 192.0.2.7")
    fake_mac._script(bins / "ifconfig", "echo '	inet 192.0.2.7 netmask 0xffffff00'")
    fake_mac._script(bins / "stat", "echo root 600")

    def go(**kwargs):
        script = tunnel.build_check_script(NAME, str(fake_mac.daemons), str(fake_mac.support))
        return fake_mac.run(
            roles={"cloudflared": True}, tunnel_hostname=NAME,
            extra={"cloudflared_daemon_dir": str(fake_mac.daemons),
                   "cloudflared_support_dir": str(fake_mac.support),
                   "macstrap_tunnel_script": script, "macstrap_tunnel_retries": 1},
            **kwargs,
        )

    fake_mac.go = go
    return fake_mac


def test_installs_then_changes_nothing(mac) -> None:
    r = mac.go(tunnel_token=TOKEN)
    assert r.returncode == 0, r.stdout + r.stderr
    assert TOKEN not in r.stdout + r.stderr
    assert mac.calls() == ["homebrew cloudflared", "homebrew dnsmasq",
                           "brew services start dnsmasq", "launchctl bootout",
                           "launchctl bootstrap"]
    token = mac.support / "token"
    assert token.read_text() == TOKEN
    assert stat.S_IMODE(token.stat().st_mode) == 0o600
    plist = mac.daemons / "com.cloudflare.cloudflared.plist"
    assert subprocess.run(["plutil", "-lint", str(plist)], capture_output=True).returncode == 0
    assert "127.0.0.1:53" in plist.read_text() and TOKEN not in plist.read_text()
    conf = (mac.dns / "mini-01.conf").read_text()
    assert f"interface-name={NAME},en0/4\ninterface-name={NAME},en1/4\n" in conf
    assert "bridge0" not in conf

    mac.log.write_text("")
    r = mac.go()
    assert r.returncode == 0, r.stdout + r.stderr
    assert [c for c in mac.calls() if not c.startswith("homebrew ")] == []


def test_check_changes_nothing(mac) -> None:
    r = mac.go(check=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "a real run asks for the tunnel token" in r.stdout
    assert mac.calls() == []
    assert list(mac.dns.iterdir()) == [] and list(mac.daemons.iterdir()) == []
    assert not mac.support.exists()


@pytest.mark.parametrize("case", ["no token", "other dns", "other service"])
def test_stops_before_changing_anything(mac, case: str) -> None:
    token, message = TOKEN, ""
    if case == "no token":
        token, message = None, "No tunnel token"
    elif case == "other dns":
        (mac.dns / "work.conf").touch()
        message = "dnsmasq already has other configuration"
    else:
        (mac.daemons / "com.cloudflare.cloudflared.plist").touch()
        message = "service without a token file"
    r = mac.go(tunnel_token=token)
    assert r.returncode != 0
    assert message in r.stdout
    assert mac.calls() == []


def test_fails_when_the_tunnel_does_not_connect(mac) -> None:
    mac._script(mac.fakebin / "curl", "exit 7")
    r = mac.go(tunnel_token=TOKEN)
    assert r.returncode != 0
    assert "cloudflared is not running" in r.stdout


# ── Health check ───────────────────────────────────────────────────────────

def test_verify_reports_each_problem(mac, capsys) -> None:
    (mac.daemons / "com.cloudflare.cloudflared.plist").touch()
    mac._script(mac.fakebin / "curl", "echo '{\"readyConnections\":0}'")
    mac._script(mac.fakebin / "dig", "echo 192.0.2.70")
    mac._script(mac.fakebin / "stat", "echo admin 644")
    script = f'PATH="{mac.fakebin}:$PATH"\n' + tunnel.build_check_script(NAME, str(mac.daemons))
    out = subprocess.run(["bash", "-s"], input=script, capture_output=True, text=True).stdout
    assert _print_tunnel(out) is True
    shown = " ".join(capsys.readouterr().out.split())
    for text in ("not connected to Cloudflare", "does not use the local DNS",
                 "points to 192.0.2.70", "readable by others (admin 644)"):
        assert text in shown


def test_no_result_is_a_failure() -> None:
    assert tunnel.parse_check_output("") == [(False, "no result from the check")]
    assert tunnel.build_check_script(None) == ""
