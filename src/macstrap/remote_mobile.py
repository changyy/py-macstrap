"""Runs on the target Mac with /usr/bin/python3 (3.9): Flutter and Android SDK.

Usage: python3 - check|apply <config JSON>      (this file on stdin)
Prints one SDK:<item>:ok|todo|blocked:<text> line per item. `apply` installs what
is missing. Downloads come from Google and are checked against its checksums.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

FLUTTER_RELEASES = "https://storage.googleapis.com/flutter_infra_release/releases"
ANDROID_REPOSITORY = "https://dl.google.com/android/repository"
FREE_GB = 15
BEGIN, END = "# BEGIN macstrap mobile", "# END macstrap mobile"


class Blocked(Exception):
    pass


def home(path):
    return os.path.expanduser(path)


def curl(url, *args):
    r = subprocess.run(["curl", "-fsSL", "--retry", "3", *args, url],
                       stdin=subprocess.DEVNULL, capture_output=True)
    if r.returncode != 0:
        raise Blocked(f"could not download {url}: {r.stderr.decode().strip()}")
    return r.stdout


def download(url, algorithm, expected, into):
    path = os.path.join(into, "download.zip")
    curl(url, "-o", path)
    digest = hashlib.new(algorithm)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    if digest.hexdigest() != expected:
        raise Blocked(f"the checksum of {url} is wrong; nothing was installed")
    # Not the zipfile module: it drops permissions and symlinks.
    subprocess.run(["/usr/bin/unzip", "-q", path, "-d", into], check=True,
                   stdin=subprocess.DEVNULL)
    os.remove(path)


def check_place(path):
    """Never create a folder where a disk should be mounted, or fill the disk."""
    parts = path.split("/")
    if parts[1] == "Volumes" and not os.path.ismount("/".join(parts[:3])):
        raise Blocked("{} is not mounted".format("/".join(parts[:3])))
    while not os.path.exists(path):
        path = os.path.dirname(path)
    if shutil.disk_usage(path).free < FREE_GB * 10**9:
        raise Blocked(f"less than {FREE_GB} GB free on the disk of {path}")


def read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


class Java:
    name = "java"

    def __init__(self, config):
        self.home = config["android"]["java_home"]

    def problem(self):
        if not os.access(os.path.join(self.home, "bin/java"), os.X_OK):
            raise Blocked(f"no JDK in {self.home}; add openjdk@17 to packages-brew.txt")

    def text(self):
        return self.home


class JavaLink:
    """Scripts often ask /usr/libexec/java_home, which does not look in Homebrew."""

    name = "java_link"
    path = "~/Library/Java/JavaVirtualMachines/macstrap.jdk"

    def __init__(self, config):
        self.bundle = config["android"]["java_home"].split("/Contents/Home")[0]

    def problem(self):
        path = home(self.path)
        if os.path.islink(path):
            return None if os.readlink(path) == self.bundle else "points to another JDK"
        if os.path.exists(path):
            raise Blocked(f"{self.path} was not created by macstrap")
        return "java_home does not find this JDK"

    def text(self):
        return "java_home finds this JDK"

    def install(self):
        path = home(self.path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.islink(path):
            os.remove(path)
        os.symlink(self.bundle, path)


class CommandLineTools:
    name = "android_tools"

    def __init__(self, config):
        self.sdk = home(config["android"]["sdk"])
        self.path = os.path.join(self.sdk, "cmdline-tools/latest")

    def problem(self):
        if not os.access(os.path.join(self.path, "bin/sdkmanager"), os.X_OK):
            return "not installed"

    def text(self):
        return self.sdk

    def install(self):
        check_place(self.sdk)
        arch = {"arm64": "aarch64", "x86_64": "x64"}[platform.machine()]
        root = ET.fromstring(curl(ANDROID_REPOSITORY + "/repository2-3.xml"))
        found = "./remotePackage[@path='cmdline-tools;latest']/archives/archive"
        for archive in root.findall(found):
            if archive.findtext("host-os") == "macosx" \
                    and archive.findtext("host-arch") in (None, arch):
                break
        else:
            raise Blocked("Google lists no command-line tools for this Mac")
        checksum = archive.find("complete/checksum")
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".macstrap-", dir=self.sdk) as tmp:
            download("{}/{}".format(ANDROID_REPOSITORY, archive.findtext("complete/url")),
                     checksum.get("type", "sha1"), checksum.text, tmp)
            if os.path.exists(self.path):  # incomplete, otherwise nothing is missing
                shutil.rmtree(self.path)
            os.rename(os.path.join(tmp, "cmdline-tools"), self.path)


class AndroidPackages:
    name = "android_packages"

    def __init__(self, config):
        self.sdk = home(config["android"]["sdk"])
        self.java = config["android"]["java_home"]
        self.packages = config["android"]["packages"]

    def missing(self):
        return [p for p in self.packages
                if not os.path.exists(os.path.join(self.sdk, *p.split(";"), "package.xml"))]

    def problem(self):
        missing = self.missing()
        return "missing " + ", ".join(missing) if missing else None

    def text(self):
        return ", ".join(self.packages)

    def install(self):
        check_place(self.sdk)
        manager = os.path.join(self.sdk, "cmdline-tools/latest/bin/sdkmanager")
        env = dict(os.environ, JAVA_HOME=self.java)
        # Accepting is a setting (accept_licenses), checked before this runs.
        for args in (["--licenses"], self.missing()):
            r = subprocess.run([manager, "--sdk_root=" + self.sdk, *args], env=env,
                               input="y\n" * 100, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True)
            if r.returncode != 0:
                raise Blocked("sdkmanager failed: " + " ".join(r.stdout.split())[-600:])


class Flutter:
    name = "flutter"

    def __init__(self, config):
        self.version = config["flutter"]["version"]
        self.path = home(config["flutter"]["path"])
        self.marker = os.path.join(self.path, "bin/cache/.macstrap")  # ignored by Git

    def installed(self):
        found = read_json(os.path.join(self.path, "bin/cache/flutter.version.json"))
        return found.get("frameworkVersion") or read_json(self.marker).get("version")

    def problem(self):
        if not os.path.lexists(self.path) or (
                os.path.isdir(self.path) and not os.listdir(self.path)):
            return "not installed"
        found = self.installed()
        if found == self.version:
            return None
        if not os.path.exists(self.marker):
            raise Blocked(f"{self.path} already exists and was not installed by macstrap")
        return f"is {found}"

    def text(self):
        return f"{self.version} in {self.path}"

    def install(self):
        parent = os.path.dirname(self.path)
        check_place(self.path)
        arch = {"arm64": "arm64", "x86_64": "x64"}[platform.machine()]
        for release in json.loads(curl(FLUTTER_RELEASES + "/releases_macos.json"))["releases"]:
            if release["version"] == self.version and release.get("dart_sdk_arch") == arch:
                break
        else:
            raise Blocked(f"there is no Flutter {self.version} for this Mac")
        os.makedirs(parent, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".macstrap-", dir=parent) as tmp:
            download("{}/{}".format(FLUTTER_RELEASES, release["archive"]),
                     "sha256", release["sha256"], tmp)
            new = os.path.join(tmp, "flutter")
            marker = os.path.join(new, "bin/cache/.macstrap")
            os.makedirs(os.path.dirname(marker), exist_ok=True)
            with open(marker, "w") as f:
                json.dump({"version": self.version}, f)
            if os.path.lexists(self.path):  # empty, or an older one from macstrap
                os.rename(self.path, os.path.join(tmp, "old"))
            os.rename(new, self.path)


class FlutterConfig:
    """Flutter then finds the SDK and JDK without environment variables."""

    name = "flutter_config"

    def __init__(self, config):
        self.flutter = os.path.join(home(config["flutter"]["path"]), "bin/flutter")
        self.want = {"android-sdk": home(config["android"]["sdk"]),
                     "jdk-dir": config["android"]["java_home"]}

    def problem(self):
        base = os.environ.get("XDG_CONFIG_HOME") or home("~/.config")
        for path in (os.path.join(base, "flutter/settings"), home("~/.flutter_settings")):
            found = read_json(path)
            if found:
                break
        if any(found.get(k) != v for k, v in self.want.items()):
            return "does not use this Android SDK and JDK"

    def text(self):
        return "uses this Android SDK and JDK"

    def install(self):
        args = ["--{}={}".format(*item) for item in self.want.items()]
        r = subprocess.run([self.flutter, "config", *args], stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if r.returncode != 0:
            raise Blocked("flutter config failed: " + " ".join(r.stdout.split())[-600:])


class Shell:
    """A marked block in ~/.zshenv, which also SSH commands read."""

    name = "shell"
    path = "~/.zshenv"

    def __init__(self, config):
        lines, paths = [], []
        if "flutter" in config:
            paths += [home(config["flutter"]["path"]) + "/bin", home("~/.pub-cache/bin")]
        if "android" in config:
            sdk = home(config["android"]["sdk"])
            lines += ['export JAVA_HOME="{}"'.format(config["android"]["java_home"]),
                      f'export ANDROID_HOME="{sdk}"']
            paths += [sdk + "/cmdline-tools/latest/bin", sdk + "/platform-tools"]
        lines.append('export PATH="{}:$PATH"'.format(":".join(paths)))
        self.block = "\n".join([BEGIN, *lines, END]) + "\n"

    def read(self):
        try:
            with open(home(self.path)) as f:
                return f.read()
        except FileNotFoundError:
            return ""

    def problem(self):
        return None if self.block in self.read() else "PATH is not set in " + self.path

    def text(self):
        return "PATH is set in " + self.path

    def install(self):
        pattern = re.escape(BEGIN) + r"\n.*?" + re.escape(END) + r"\n"
        rest = re.sub(pattern, "", self.read(), flags=re.S)
        if rest and not rest.endswith("\n"):
            rest += "\n"
        with open(home(self.path), "w") as f:
            f.write(rest + self.block)


def items(config):
    found = []
    if "android" in config:
        found.append(Java)
        if config["android"]["java_home"].endswith(".jdk/Contents/Home"):
            found.append(JavaLink)
        found += [CommandLineTools, AndroidPackages]
    if "flutter" in config:
        found.append(Flutter)
        if "android" in config:
            found.append(FlutterConfig)
    return [cls(config) for cls in [*found, Shell]]


def main(mode, config):
    failed = False
    for item in items(config):
        try:
            problem = item.problem()
            if problem and mode == "apply":
                item.install()
                problem = item.problem()
            status, text = ("todo", problem) if problem else ("ok", item.text())
        except (Blocked, OSError, subprocess.CalledProcessError) as exc:
            status, text = "blocked", str(exc)
        print(f"SDK:{item.name}:{status}:{text}", flush=True)
        failed = failed or status != "ok"
        if failed and mode == "apply":
            return 1  # later items build on earlier ones
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], json.loads(sys.argv[2])))
