"""remote_mobile.py installs exactly what is declared, from verified downloads."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import click
import pytest

from macstrap import remote_mobile
from macstrap.commands.verify import _print_sdks
from macstrap.config import load_settings
from macstrap.mobile import (
    AndroidSettings,
    FlutterSettings,
    MobileSettings,
    build_check_script,
    remote_source,
)

PACKAGES = ["platform-tools", "platforms;android-36"]


class Mac:
    """Google's download servers and tools, faked with files below `root`."""

    def __init__(self, root: Path) -> None:
        self.root, self.home, self.web = root, root / "home", root / "web"
        self.bin, self.log = root / "bin", root / "calls.log"
        for d in (self.home, self.web, self.bin):
            d.mkdir()
        self.java = root / "open.jdk/Contents/Home"
        self.script(self.java / "bin/java", "exit 0")
        # curl -fsSL --retry 3 [-o file] url
        self.script(self.bin / "curl", f'''
echo "curl ${{@: -1}}" >> "{self.log}"
f="{self.web}/$(basename "${{@: -1}}")"
[ -f "$f" ] || {{ echo "404" >&2; exit 22; }}
if [ "$4" = -o ]; then cp "$f" "$5"; else cat "$f"; fi''')
        manager = f'''#!/bin/bash
echo "sdkmanager $* java=$JAVA_HOME" >> "{self.log}"
root="${{1#--sdk_root=}}"; shift
[ "$1" = --licenses ] && exit 0
for p in "$@"; do d="$root/${{p//;//}}"; mkdir -p "$d"; touch "$d/package.xml"; done
'''
        sha1 = self.zip("tools.zip", {"cmdline-tools/bin/sdkmanager": manager}, "sha1")
        archive = ("<archive><complete><checksum type='sha1'>{}</checksum><url>{}</url></complete>"
                   "<host-os>{}</host-os></archive>")
        (self.web / "repository2-3.xml").write_text(
            "<r><remotePackage path='cmdline-tools;latest'><archives>"
            + archive.format("0", "linux.zip", "linux")
            + archive.format(sha1, "tools.zip", "macosx")
            + "</archives></remotePackage></r>")
        self.releases = []
        self.release("3.1.0")
        self.release("3.2.0")
        self.mobile = MobileSettings(
            FlutterSettings("3.1.0", str(root / "sdk/flutter")),
            AndroidSettings(str(root / "sdk/android"), PACKAGES, str(self.java), True))

    @staticmethod
    def script(path: Path, body: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/bash\n{body}\n")
        path.chmod(0o755)

    def zip(self, name: str, files: dict[str, str], algorithm: str) -> str:
        with zipfile.ZipFile(self.web / name, "w") as z:
            for path, text in files.items():
                info = zipfile.ZipInfo(path)
                info.external_attr = 0o100755 << 16
                z.writestr(info, text)
        return hashlib.new(algorithm, (self.web / name).read_bytes()).hexdigest()

    def release(self, version: str) -> None:
        flutter = f'''#!/bin/bash
echo "flutter $*" >> "{self.log}"
mkdir -p "$HOME/.config/flutter"
printf '{{"%s":"%s","%s":"%s"}}' $(printf '%s\\n' "${{@:2}}" | sed 's/^--//; s/=/ /') \\
  > "$HOME/.config/flutter/settings"
'''
        sha = self.zip(f"flutter-{version}.zip", {"flutter/bin/flutter": flutter}, "sha256")
        for arch in ("arm64", "x64"):
            self.releases.append({"version": version, "dart_sdk_arch": arch, "sha256": sha,
                                  "archive": f"stable/flutter-{version}.zip"})
        (self.web / "releases_macos.json").write_text(json.dumps({"releases": self.releases}))

    def run(self, mode: str) -> dict[str, tuple[str, str]]:
        clean = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
        r = subprocess.run(
            [sys.executable, "-", mode, json.dumps(self.mobile.config())],
            input=remote_source().replace("FREE_GB = 15", "FREE_GB = 0"),  # any test machine
            capture_output=True, text=True,
            env={**clean, "HOME": str(self.home), "PATH": f"{self.bin}:{os.environ['PATH']}"})
        assert not r.stderr, r.stderr
        lines = [line.split(":", 3) for line in r.stdout.splitlines()]
        return {name: (status, text) for _, name, status, text in lines}

    def calls(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []


@pytest.fixture
def mac(tmp_path: Path, monkeypatch) -> Mac:
    if sys.platform != "darwin":
        pytest.skip("targets macOS")
    return Mac(tmp_path)


def states(result: dict[str, tuple[str, str]]) -> set[str]:
    return {status for status, _ in result.values()}


def test_installs_once_and_keeps_the_shell_file(mac) -> None:
    (mac.home / ".zshenv").write_text("export MINE=1")
    before = mac.run("check")
    assert before["java"][0] == "ok"
    assert before["android_packages"] == ("todo", "missing platform-tools, platforms;android-36")
    assert mac.calls() == []
    assert not (mac.root / "sdk").exists()

    assert states(mac.run("apply")) == {"ok"}
    sdk = mac.mobile.android.sdk
    assert f"sdkmanager --sdk_root={sdk} {' '.join(PACKAGES)} java={mac.java}" in mac.calls()
    assert f"flutter config --android-sdk={sdk} --jdk-dir={mac.java}" in mac.calls()
    assert not list(Path(sdk).glob(".macstrap-*"))
    assert not list((mac.root / "sdk").glob(".macstrap-*"))
    path = subprocess.run(
        ["zsh", "-c", "echo $MINE; command -v flutter sdkmanager; echo $ANDROID_HOME"],
        capture_output=True, text=True, env={"HOME": str(mac.home), "PATH": "/usr/bin:/bin"})
    assert path.stdout.splitlines() == [
        "1", f"{mac.root}/sdk/flutter/bin/flutter",
        f"{sdk}/cmdline-tools/latest/bin/sdkmanager", sdk]

    count, text = len(mac.calls()), (mac.home / ".zshenv").read_text()
    assert states(mac.run("check")) == {"ok"}
    assert states(mac.run("apply")) == {"ok"}
    assert len(mac.calls()) == count
    assert (mac.home / ".zshenv").read_text() == text


def test_jdk_is_registered_for_java_home(mac) -> None:
    link = mac.home / "Library/Java/JavaVirtualMachines/macstrap.jdk"
    assert mac.run("check")["java_link"][0] == "todo"
    assert not link.is_symlink()
    link.parent.mkdir(parents=True)
    link.symlink_to("/old.jdk")
    assert states(mac.run("apply")) == {"ok"}
    assert link.readlink() == mac.root / "open.jdk"
    link.unlink()
    link.mkdir()
    assert "not created by macstrap" in mac.run("apply")["java_link"][1]


def test_a_new_version_replaces_the_old_one(mac) -> None:
    mac.run("apply")
    mac.mobile.flutter.version = "3.2.0"
    assert mac.run("check")["flutter"] == ("todo", "is 3.1.0")
    assert states(mac.run("apply")) == {"ok"}
    assert mac.run("check")["flutter"][0] == "ok"


def test_somebody_elses_flutter_is_never_replaced(mac) -> None:
    own = Path(mac.mobile.flutter.path) / "my-work.txt"
    own.parent.mkdir(parents=True)
    own.write_text("mine")
    assert "not installed by macstrap" in mac.run("check")["flutter"][1]
    assert mac.run("apply")["flutter"][0] == "blocked"
    assert own.read_text() == "mine"


@pytest.mark.parametrize("archive, item", [
    ("tools.zip", "android_tools"), ("flutter-3.1.0.zip", "flutter")])
def test_a_changed_download_is_not_installed(mac, archive, item) -> None:
    with (mac.web / archive).open("ab") as f:
        f.write(b"x")
    result = mac.run("apply")
    assert result[item][0] == "blocked"
    assert "checksum" in result[item][1]
    assert list(result)[-1] == item  # nothing after it was tried
    assert mac.run("check")[item] == ("todo", "not installed")


def test_problems_are_reported_before_downloading(mac) -> None:
    mac.mobile.android.sdk = "/Volumes/macstrap-no-such-disk/sdk"
    assert "is not mounted" in mac.run("apply")["android_tools"][1]
    mac.mobile.android.java_home = str(mac.root / "nothing")
    assert "add openjdk@17" in mac.run("apply")["java"][1]
    assert mac.calls() == []


def test_unknown_flutter_version(mac) -> None:
    mac.mobile.flutter.version = "9.9.9"
    assert "there is no Flutter 9.9.9" in mac.run("apply")["flutter"][1]


def test_full_disk(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(remote_mobile, "FREE_GB", 10**9)
    with pytest.raises(remote_mobile.Blocked, match="GB free"):
        remote_mobile.check_place(str(tmp_path / "a/b"))


def test_flutter_without_android(mac) -> None:
    mac.mobile.android = AndroidSettings()
    assert set(mac.run("check")) == {"flutter", "shell"}
    assert states(mac.run("apply")) == {"ok"}
    assert "ANDROID_HOME" not in (mac.home / ".zshenv").read_text()


def test_role_and_verify(fake_mac) -> None:
    mobile = MobileSettings(android=AndroidSettings(
        "~/sdk", PACKAGES, "/nonexistent/jdk", True))
    r = fake_mac.run(check=True, mobile=mobile)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Would install: java: no JDK in /nonexistent/jdk" in r.stdout
    r = fake_mac.run(mobile=mobile)
    assert r.returncode != 0
    assert "were not changed. java: no JDK" in r.stdout
    assert fake_mac.calls() == []
    out = subprocess.run(["bash", "-s"], input=build_check_script(mobile), text=True,
                         capture_output=True, env={**os.environ, "HOME": str(fake_mac.home)})
    assert _print_sdks(out.stdout) is True
    assert "SDK:android_tools:todo:not installed" in out.stdout


def test_nothing_declared() -> None:
    assert MobileSettings().config() == {}
    assert build_check_script(MobileSettings()) == ""
    assert _print_sdks("") is True


def _load(tmp_path: Path, text: str):
    (tmp_path / "settings.toml").write_text(text)
    return load_settings([tmp_path])


def test_settings(tmp_path: Path) -> None:
    s = _load(tmp_path, '[flutter]\nversion = "3.1.0"\npath = "~/flutter"\n[android]\n'
              'sdk = "~/sdk"\npackage = []\naccept_licenses = true\npackages = ["ndk;28.2.1"]\n')
    assert s.mobile.config()["flutter"] == {"version": "3.1.0", "path": "~/flutter"}
    assert s.mobile.config()["android"]["packages"] == ["ndk;28.2.1"]
    assert "did you mean 'packages'?" in s.warnings[0]


@pytest.mark.parametrize("text, message", [
    ('[flutter]\nversion = "stable"', "stable release"),
    ('[flutter]\nversion = "3.1.0"', "both version and path"),
    ('[flutter]\npath = "/a b/c"', "without spaces"),
    ('[flutter]\npath = "~/../x"', "without spaces"),
    ('[flutter]\npath = "/"', "without spaces"),
    ('[android]\nsdk = "~/$(x)"', "without spaces"),
    ('[android]\npackages = ["--licenses"]', "sdkmanager names"),
    ('[android]\npackages = ["a;../.."]', "sdkmanager names"),
    ('[android]\nsdk = "~/sdk"\npackages = ["ndk;1"]', "accept_licenses = true"),
    ('[android]\naccept_licenses = 1', "true or false"),
    ('[android]\naccept_licenses = true', "needs sdk"),
])
def test_mistakes_are_errors(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(click.ClickException, match=message):
        _load(tmp_path, text + "\n")
