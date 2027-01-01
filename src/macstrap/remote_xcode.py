"""Runs on the target Mac with /usr/bin/python3 (3.9) and imports nothing else.

Usage: remote_xcode.py check|apply JSON

`apply` needs root. The role has expanded the .xip file in `staging` before. Prints
XCODE:item:ok|todo|blocked:text lines. Xcode is selected last: until its license
is accepted, git and python3 in /usr/bin would stop working.
"""

import json
import os
import platform
import shutil
import subprocess
import sys

FREE_GB = 30
SDKS = {"iOS": "iphoneos", "tvOS": "appletvos", "watchOS": "watchos", "visionOS": "xros"}


class Blocked(Exception):
    """Something the user has to solve first."""


def call(*args):
    return subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True)


def change(*args):
    r = call(*args)
    if r.returncode != 0:
        raise Blocked("{} failed: {}".format(
            " ".join([os.path.basename(args[0]), *args[1:]]), " ".join(r.stdout.split())[-500:]))


def read(app, file, key):
    r = call("/usr/libexec/PlistBuddy", "-c", "Print " + key, f"{app}/Contents/{file}.plist")
    return r.stdout.strip() if r.returncode == 0 else None


def version_of(app):
    return read(app, "version", "CFBundleShortVersionString")


def numbers(version):
    return [int(n) for n in version.split(".")]


class Item:
    def __init__(self, config):
        self.config = config
        self.app = config["app"]
        self.developer = self.app + "/Contents/Developer"
        self.xcodebuild = self.developer + "/usr/bin/xcodebuild"


class Xcode(Item):
    name = "xcode"

    def recorded(self):
        try:
            with open(self.config["record"]) as f:
                return f.read().strip()
        except OSError:
            return None

    def problem(self):
        want, found = self.config["version"], version_of(self.app)
        if found == want:
            return None
        if os.path.lexists(self.app):
            if found is None or self.recorded() != found:
                raise Blocked("{} is {} and was not installed by macstrap; remove it or declare "
                              "that version".format(self.app, found or "not a complete Xcode"))
            if call("/usr/bin/pgrep", "-x", "Xcode|xcodebuild").returncode == 0:
                raise Blocked("Xcode or xcodebuild is running")
        if shutil.disk_usage(os.path.dirname(self.app)).free < FREE_GB * 10**9:
            raise Blocked(f"less than {FREE_GB} GB free")
        return f"is {found}" if found else "not installed"

    def text(self):
        return self.config["version"]

    def install(self):
        new = self.config["staging"] + "/Xcode.app"
        if version_of(new) != self.config["version"]:
            raise Blocked("the .xip file contains Xcode {}, but [xcode] declares {}".format(
                version_of(new), self.config["version"]))
        need, have = read(new, "Info", "LSMinimumSystemVersion"), platform.mac_ver()[0]
        if need and numbers(have) < numbers(need):
            raise Blocked(f"this Xcode needs macOS {need}; this Mac has {have}")
        # Signed by Apple itself, unlike the copy that the App Store installs
        change("/usr/bin/codesign", "--verify", "--strict", "-R=anchor apple", new)
        if os.geteuid() == 0:
            change("/usr/sbin/chown", "-R", "root:wheel", new)
        old = self.config["staging"] + "/old.app"
        if os.path.lexists(self.app):
            os.rename(self.app, old)
        try:
            os.rename(new, self.app)
        except OSError:
            if os.path.lexists(old):
                os.rename(old, self.app)
            raise
        os.makedirs(os.path.dirname(self.config["record"]), exist_ok=True)
        with open(self.config["record"], "w") as f:
            f.write(self.config["version"] + "\n")


class License(Item):
    name = "license"

    def problem(self):
        if call(self.xcodebuild, "-license", "check").returncode != 0:
            return "not accepted"

    def text(self):
        return "accepted"

    def install(self):
        change(self.xcodebuild, "-license", "accept")


class FirstLaunch(Item):
    name = "first_launch"

    def problem(self):
        if call(self.xcodebuild, "-checkFirstLaunchStatus").returncode != 0:
            return "additional components are not installed"

    def text(self):
        return "additional components are installed"

    def install(self):
        change(self.xcodebuild, "-runFirstLaunch")


class Platform(Item):
    def __init__(self, config, system):
        super().__init__(config)
        self.platform = system
        self.name = "platform_" + system

    def simctl(self, *args):
        r = subprocess.run([self.developer + "/usr/bin/simctl", "runtime", *args, "-j"],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True)
        try:
            return json.loads(r.stdout)
        except ValueError:
            raise Blocked("simctl gives no list: " + " ".join(r.stderr.split())[-300:]) from None

    def problem(self):
        prefix = SDKS[self.platform]
        for key, match in self.simctl("match", "list").items():
            if key.startswith(prefix):
                build = match.get("chosenRuntimeBuild") or match.get("sdkBuild")
                break
        else:
            raise Blocked(f"this Xcode has no {self.platform} SDK")
        ready = [r.get("build") for r in self.simctl("list").values() if r.get("state") == "Ready"]
        return None if build in ready else "not downloaded"

    def text(self):
        return "installed"

    def install(self):
        change(self.xcodebuild, "-downloadPlatform", self.platform)


class Selected(Item):
    name = "selected"

    def problem(self):
        found = call("/usr/bin/xcode-select", "-p").stdout.strip()
        return None if found == self.developer else f"xcode-select uses {found}"

    def text(self):
        return "used by xcode-select"

    def install(self):
        change("/usr/bin/xcode-select", "-s", self.developer)


def main(mode, config):
    items = [Xcode(config), License(config), FirstLaunch(config),
             *(Platform(config, p) for p in config["platforms"]), Selected(config)]
    failed = False
    for item in items:
        try:
            if failed and not os.path.exists(item.xcodebuild):
                status, text = "todo", "needs Xcode first"
            else:
                problem = item.problem()
                if problem and mode == "apply":
                    item.install()
                    problem = item.problem()
                status, text = ("todo", problem) if problem else ("ok", item.text())
        except (Blocked, OSError) as exc:
            status, text = "blocked", str(exc)
        print(f"XCODE:{item.name}:{status}:{text}", flush=True)
        failed = failed or status != "ok"
        if failed and mode == "apply":
            return 1  # later items build on earlier ones
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], json.loads(sys.argv[2])))
