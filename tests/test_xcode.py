"""[xcode]: sending Xcode to the target and setting it up, with faked Apple tools."""

from __future__ import annotations

import json
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import click
import pytest
from click.testing import CliRunner

from macstrap import remote_xcode, xcode
from macstrap.cli import main
from macstrap.commands import run
from macstrap.commands.verify import _print_sdks
from macstrap.config import load_settings
from macstrap.xcode import XcodeSettings

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="needs macOS tools")

SCRIPT, COPY = xcode.remote_source(), xcode.COPY

XCODEBUILD = """#!/bin/bash
echo "xcodebuild $*" >> "{log}"
case "$1 $2" in
  "-license check") [ -f "{root}/licensed" ] ;;
  "-license accept") touch "{root}/licensed" ;;
  "-checkFirstLaunchStatus ") [ -f "{root}/launched" ] ;;
  "-runFirstLaunch ") touch "{root}/launched" ;;
  "-downloadPlatform "*) [ ! -f "{root}/offline" ] && touch "{root}/$2" ;;
esac
"""
SIMCTL = """#!/bin/bash
if [ "$2" = match ]; then
  echo '{{"iphoneos27.3": {{"chosenRuntimeBuild": "24C60", "sdkBuild": "24C60"}}}}'
elif [ -f "{root}/iOS" ]; then
  echo '{{"A": {{"build": "24C60", "state": "Ready"}}}}'
else
  echo '{{"A": {{"build": "24A1", "state": "Ready"}}}}'
fi
"""


class Mac:
    """A target and a source Xcode below `root`."""

    def __init__(self, root: Path) -> None:
        self.root, self.log = root, root / "tools.log"
        self.log.touch()
        self.bin = root / "tools"
        self.selected = root / "selected"
        self.selected.write_text("/Library/Developer/CommandLineTools")
        self.script("codesign", f'[[ "$*" == *"-R=anchor apple"* ]] && [ ! -f "{root}/damaged" ]')
        self.script("xip", 'tar xf "$2"')
        self.script("pgrep", f'[ -f "{root}/running" ]')
        self.script("xcode-select", f'if [ "$1" = -p ]; then cat "{self.selected}"; '
                                    f'else printf %s "$2" > "{self.selected}"; fi')
        self.source = self.archive("27.3")
        self.settings = XcodeSettings("27.3", str(self.source), ["iOS"], True)
        (root / "Applications").mkdir()
        self.config = {
            **self.settings.config(),
            "app": str(root / "Applications/Xcode.app"),
            "staging": str(root / "Applications/.macstrap-xcode"),
            "record": str(root / "support/xcode-version"),
        }
        self.app = Path(self.config["app"])

    def script(self, name: str, body: str) -> None:
        self.bin.mkdir(exist_ok=True)
        (self.bin / name).write_text(f"#!/bin/bash\n{body}\n")
        (self.bin / name).chmod(0o755)

    def make(self, folder: str, version: str, macos: str = "14.0") -> Path:
        app = self.root / folder / "Xcode.app"
        tools = app / "Contents/Developer/usr/bin"
        tools.mkdir(parents=True, exist_ok=True)
        for name, text in (("xcodebuild", XCODEBUILD), ("simctl", SIMCTL)):
            (tools / name).write_text(text.format(log=self.log, root=self.root))
            (tools / name).chmod(0o755)
        for name, key, value in (("version", "CFBundleShortVersionString", version),
                                 ("Info", "LSMinimumSystemVersion", macos)):
            (app / f"Contents/{name}.plist").write_bytes(plistlib.dumps({key: value}))
        return app

    def archive(self, version: str, macos: str = "14.0") -> Path:
        """A stand-in for a .xip file."""
        app = self.make(f"source-{version}-{macos}", version, macos)
        path = self.root / f"Xcode_{version}_{macos}.xip"
        subprocess.run(["tar", "cf", str(path), "-C", str(app.parent), "Xcode.app"], check=True)
        return path

    def remote(self) -> str:
        """The real script with the faked system tools."""
        text = SCRIPT.replace("FREE_GB = 30", "FREE_GB = 0")
        for name in ("codesign", "pgrep", "xcode-select"):
            assert f"/usr/bin/{name}" in text
            text = text.replace(f"/usr/bin/{name}", str(self.bin / name))
        return text

    def run(self, mode: str) -> dict[str, tuple[str, str]]:
        r = subprocess.run(["/usr/bin/python3", "-", mode, json.dumps(self.config)],
                           input=self.remote(), capture_output=True, text=True)
        assert not r.stderr, r.stderr
        lines = [line.split(":", 3) for line in r.stdout.splitlines()]
        return {name: (status, text) for _, name, status, text in lines}

    def copy_script(self) -> str:
        assert "/usr/bin/xip" in COPY
        return COPY.replace("/usr/bin/xip", str(self.bin / "xip"))

    def copy(self, source: Path | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["/bin/bash", "-c", self.copy_script(), "x", str(source or self.source),
             self.config["staging"], "bash", "-c"], capture_output=True, text=True)


@pytest.fixture
def mac(tmp_path: Path) -> Mac:
    return Mac(tmp_path)


def states(result: dict[str, tuple[str, str]]) -> set[str]:
    return {status for status, _ in result.values()}


def test_installs_once_and_selects_last(mac) -> None:
    before = mac.run("check")
    assert before["xcode"] == ("todo", "not installed")
    assert before["license"] == ("todo", "needs Xcode first")
    assert mac.run("apply") == {
        "xcode": ("blocked", "the .xip file contains Xcode None, but [xcode] declares 27.3")}
    assert mac.copy().returncode == 0
    result = mac.run("apply")
    assert states(result) == {"ok"}, result
    assert list(result) == ["xcode", "license", "first_launch", "platform_iOS", "selected"]
    assert mac.selected.read_text() == f"{mac.app}/Contents/Developer"
    assert states(mac.run("check")) == {"ok"}
    mac.log.write_text("")
    assert states(mac.run("apply")) == {"ok"}
    assert not {"accept", "-runFirstLaunch", "-downloadPlatform"} & set(mac.log.read_text().split())


def test_replaces_only_its_own_xcode(mac) -> None:
    mac.make("Applications", "26.1")
    assert "not installed by macstrap" in mac.run("check")["xcode"][1]
    record = Path(mac.config["record"])
    record.parent.mkdir()
    record.write_text("26.1\n")
    assert mac.run("check")["xcode"] == ("todo", "is 26.1")
    (mac.root / "running").touch()
    assert "running" in mac.run("check")["xcode"][1]
    (mac.root / "running").unlink()
    mac.copy()
    (mac.root / "damaged").touch()
    assert mac.run("apply")["xcode"][0] == "blocked"
    assert remote_xcode.version_of(str(mac.app)) == "26.1"
    (mac.root / "damaged").unlink()
    assert states(mac.run("apply")) == {"ok"}
    assert remote_xcode.version_of(str(mac.app)) == "27.3"


def test_a_failed_download_does_not_select_xcode(mac) -> None:
    mac.copy()
    (mac.root / "offline").touch()
    result = mac.run("apply")
    assert result["platform_iOS"][0] == "blocked"
    assert "selected" not in result
    assert "CommandLineTools" in mac.selected.read_text()
    assert mac.run("check")["platform_iOS"] == ("todo", "not downloaded")


def test_an_interrupted_copy_is_an_error(mac) -> None:
    assert mac.copy(mac.root / "nothing").returncode != 0


def test_a_file_that_does_not_fit_is_not_installed(mac) -> None:
    for version, macos, text in (("27.4", "14.0", "contains Xcode 27.4"),
                                 ("27.3", "99.0", "needs macOS 99.0")):
        mac.copy(mac.archive(version, macos))
        assert text in mac.run("apply")["xcode"][1]
        assert not mac.app.exists()
        shutil.rmtree(mac.config["staging"])


def test_check_source(mac) -> None:
    for path, text in (("", "--xcode-xip"), (mac.root / "no.xip", "There is no"),
                       (mac.source, "signature")):
        r = subprocess.run(["/bin/bash", "-c", xcode.CHECK_SOURCE, "x", str(path), "URL"],
                           capture_output=True, text=True)
        assert r.returncode == 1 and text in r.stdout and "from URL" in r.stdout


def test_role(fake_mac, tmp_path, monkeypatch) -> None:
    (tmp_path / "x").mkdir()
    mac = Mac(tmp_path / "x")
    monkeypatch.setattr(XcodeSettings, "config", lambda self: {**mac.config,
                                                               "version": self.version})
    monkeypatch.setattr(xcode, "remote_source", mac.remote)
    monkeypatch.setattr(xcode, "COPY", mac.copy_script())
    extra = {"macstrap_xcode_ssh": ["bash", "-c"]}

    r = fake_mac.run(check=True, xcode=mac.settings, extra=extra)
    assert r.returncode != 0
    assert "The signature of" in r.stdout
    monkeypatch.setattr(xcode, "CHECK_SOURCE", xcode.CHECK_SOURCE.replace(
        "/usr/sbin/pkgutil", "true"))
    r = fake_mac.run(check=True, xcode=mac.settings, extra=extra)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Would change: xcode: not installed" in r.stdout
    assert not mac.app.exists()


    nothing = XcodeSettings("27.3", None, [], True)
    assert fake_mac.run(check=True, xcode=nothing, extra=extra).returncode == 0
    r = fake_mac.run(xcode=nothing, extra=extra)
    assert r.returncode != 0 and "use --xcode-xip" in r.stdout

    (mac.root / "damaged").touch()
    assert fake_mac.run(xcode=mac.settings, extra=extra).returncode != 0
    assert not mac.app.exists() and not Path(mac.config["staging"]).exists()
    (mac.root / "damaged").unlink()

    r = fake_mac.run(xcode=mac.settings, extra=extra)
    assert r.returncode == 0, r.stdout + r.stderr
    assert states(mac.run("check")) == {"ok"}
    assert not Path(mac.config["staging"]).exists()
    r = fake_mac.run(xcode=mac.settings, extra=extra)
    assert "Xcode is already correct" in r.stdout and "changed=0" in r.stdout


@pytest.fixture
def source(monkeypatch, tmp_path):
    """Call _get_xcode_source with `found` on the target and `typed` in the terminal."""
    def get(settings, given=None, found="", typed=(), ask=True, tty=True):
        answers = iter(typed)
        monkeypatch.setattr(run.subprocess, "run", lambda *a, **k: SimpleNamespace(
            returncode=0, stdout=found + "\n"))
        monkeypatch.setattr(run.sys, "stdin", SimpleNamespace(isatty=lambda: tty))
        monkeypatch.setattr(run.click, "prompt", lambda *a, **k: next(answers))
        return run._get_xcode_source(settings, given, "host", "user", ask)
    return get


def test_asks_for_the_file_only_when_needed(source, tmp_path) -> None:
    file = tmp_path / "my Xcode.xip"
    file.touch()
    settings = XcodeSettings("27.3", None, [], True)
    assert source(settings, found="27.3") is None
    assert source(settings, given=str(file)) == str(file)
    assert source(settings, ask=False) is None
    assert source(settings, tty=False) is None
    dragged = str(file).replace(" ", "\\ ") + " "
    for typed in (str(file), dragged, f"'{file}'"):
        answers = ["/no.xip", str(tmp_path), typed]
        assert source(settings, found="26.1", typed=answers) == str(file)
    settings.source = "/gone.xip"
    assert source(settings, typed=[str(file)]) == str(file)
    assert source(settings, found="27.3") == "/gone.xip"


def test_verify_output(capsys) -> None:
    assert _print_sdks("XCODE:xcode:ok:27.3\nSDK:java:todo:x", "Xcode", "XCODE") is False
    assert _print_sdks("SDK:java:ok:x", "Xcode", "XCODE") is True  # no result is a failure


def test_settings(tmp_path) -> None:
    def load(text: str):
        (tmp_path / "settings.toml").write_text(text)
        return load_settings([tmp_path])

    s = load('[xcode]\nversion = "27.3"\nsource = "~/x.xip"\n'
             'platforms = ["iOS"]\naccept_license = true\nplatform = 1')
    assert s.xcode.config()["version"] == "27.3"
    assert "did you mean 'platforms'?" in s.warnings[0]
    assert load("").xcode.config() == {}
    for text, message in (
        ("version = 27.3", "must be a string"), ('version = "27.3"', "xcode.pdf"),
        ('source = "/x.app"', ".xip file"),
        ('source = "x.xip"', "on this Mac"), ('platforms = ["ios"]', "must be a list of iOS"),
        ("accept_license = 1", "true or false"), ('platforms = ["iOS"]', "needs version"),
    ):
        with pytest.raises(click.ClickException, match=message):
            load(f"[xcode]\n{text}")


def test_old_command_name_still_works(monkeypatch) -> None:
    from macstrap.commands import install_xcode_tools as tools
    monkeypatch.setattr(tools, "_clt_installed", lambda: True)
    r = CliRunner().invoke(main, ["local", "install-xcode"])
    assert r.exit_code == 0 and "now called install-xcode-tools" in r.output
    listed = CliRunner().invoke(main, ["local", "--help"]).output
    assert "install-xcode-tools" in listed and "install-xcode " not in listed
