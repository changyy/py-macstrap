"""Runs on the target Mac: stores secrets in a separate keychain and in files.

Sent over SSH as `python3 -c <this file>`; the data comes on stdin, so no secret
is ever on a command line or in a temporary file. Must work with the Python 3.9 of
the Xcode Command Line Tools and import nothing else. Prints one JSON line.
"""

import base64
import hashlib
import hmac
import json
import os
import plistlib
import secrets
import subprocess
import sys
import tempfile

HOME = os.path.expanduser("~")
KEYCHAIN = os.path.join(HOME, "Library/Keychains/macstrap.keychain-db")
LOGIN = os.path.join(HOME, "Library/Keychains/login.keychain-db")
UNLOCK_ITEM = "macstrap-keychain"  # in the login keychain
HELPER = os.path.join(HOME, ".local/bin/macstrap-unlock")
AGENT = "com.macstrap.unlock"
AGENT_PLIST = os.path.join(HOME, "Library/LaunchAgents", AGENT + ".plist")
# Which files macstrap wrote, so it never replaces one that somebody else made.
STATE = os.path.join(HOME, ".config/macstrap/secret-files.json")

HELPER_SCRIPT = """\
#!/bin/bash
# Written by macstrap. Unlocks the macstrap keychain for this login session.
# Over SSH it asks for the login password; on the desktop it does not.
keychain="$HOME/Library/Keychains/macstrap.keychain-db"
login="$HOME/Library/Keychains/login.keychain-db"
get() { security find-generic-password -a macstrap-keychain -s macstrap-keychain -w "$login" 2>/dev/null; }
if ! password=$(get); then
  [ "$1" = --no-prompt ] && exit 1
  security unlock-keychain "$login" || exit 1
  password=$(get) || { echo "The keychain password is missing. Run macstrap again." >&2; exit 1; }
fi
# Through stdin, so that ps does not show it
printf 'unlock-keychain -p %s "%s"\\n' "$password" "$keychain" | security -i >/dev/null 2>&1
security show-keychain-info "$keychain" >/dev/null 2>&1 || { echo "Could not unlock $keychain" >&2; exit 1; }
"""  # noqa: E501


class Failed(Exception):
    pass


def security(*args, stdin=""):
    # A new session has no terminal, so password questions are read from stdin.
    return subprocess.run(
        ["security", *args], input=stdin, capture_output=True, text=True, start_new_session=True
    )


def read_item(name, keychain):
    """Return the possible raw values: `-w` prints non-ASCII values as hex."""
    r = security("find-generic-password", "-a", name, "-s", name, "-w", keychain)
    if r.returncode != 0:
        return []
    text = r.stdout[:-1] if r.stdout.endswith("\n") else r.stdout
    found = [text.encode()]
    try:
        found.append(bytes.fromhex(text))
    except ValueError:
        pass
    return found


def write_item(name, value, keychain):
    security("delete-generic-password", "-a", name, "-s", name, keychain)
    command = f'add-generic-password -a "{name}" -s "{name}" -T /usr/bin/security'
    security("-i", stdin=f'{command} -X {value.hex()} "{keychain}"\n')
    if value not in read_item(name, keychain):
        raise Failed("could not write to the keychain")


def write_private(path, data, mode=0o600):
    """Create or replace a file; it is never readable by others in between."""
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".macstrap-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def read_bytes(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


class Target:
    def __init__(self, payload):
        self.check = payload["check"]
        self.salt = payload["salt"].encode()
        self.password = payload["password"]
        self.items = payload["keychain"]
        self.files = payload["files"]
        self.results = []

    def report(self, name, state, detail=""):
        self.results.append({"name": name, "state": state, "detail": detail})

    def same(self, value, entry):
        digest = hmac.new(self.salt, value, hashlib.sha256).hexdigest()
        return hmac.compare_digest(digest, entry["digest"])

    # -- Keychain ----------------------------------------------------------

    def unlock(self):
        """Unlock for this SSH session only. Returns False if that is not possible."""
        if self.password is None:
            return False
        if security("unlock-keychain", LOGIN, stdin=self.password + "\n").returncode != 0:
            raise Failed("the sudo password does not unlock the login keychain")
        stored = read_item(UNLOCK_ITEM, LOGIN)
        exists = os.path.exists(KEYCHAIN)
        if not exists and self.check:
            return True
        if exists and not stored:
            raise Failed(
                "the password of the macstrap keychain is missing. Delete that keychain with "
                f"'security delete-keychain {KEYCHAIN}' and run again"
            )
        if not stored:
            stored = [secrets.token_hex(24).encode()]
            write_item(UNLOCK_ITEM, stored[0], LOGIN)
        key = stored[0].decode()
        if not exists:
            security("create-keychain", KEYCHAIN, stdin=key + "\n" + key + "\n")
        if security("unlock-keychain", KEYCHAIN, stdin=key + "\n").returncode != 0:
            raise Failed("could not unlock the macstrap keychain")
        if not exists:
            security("set-keychain-settings", KEYCHAIN)  # no timeout, no lock on sleep
        return True

    def search_list(self):
        out = security("list-keychains", "-d", "user").stdout
        return [line.strip().strip('"') for line in out.splitlines() if line.strip()]

    def setup(self):
        """Search list, unlock helper, and unlocking at desktop login."""
        plist = plistlib.dumps({
            "Label": AGENT,
            "ProgramArguments": [HELPER, "--no-prompt"],
            "RunAtLoad": True,
        })
        helper = HELPER_SCRIPT.encode()
        listed = KEYCHAIN in self.search_list()
        files_ok = read_bytes(HELPER) == helper and read_bytes(AGENT_PLIST) == plist
        if listed and files_ok and os.path.exists(KEYCHAIN):
            self.report("macstrap keychain", "ok")
            return
        if self.check:
            self.report("macstrap keychain", "missing", "not set up")
            return
        if not listed:
            security("list-keychains", "-d", "user", "-s", *self.search_list(), KEYCHAIN)
            if KEYCHAIN not in self.search_list():
                raise Failed("could not add the macstrap keychain to the search list")
        if not files_ok:
            write_private(HELPER, helper, 0o700)
            write_private(AGENT_PLIST, plist, 0o644)
        # Unlocks it on the desktop now. Without a desktop login this fails, and
        # the agent runs at the next login instead.
        domain = f"gui/{os.getuid()}"
        for args in (["bootout", domain + "/" + AGENT], ["bootstrap", domain, AGENT_PLIST]):
            subprocess.run(["launchctl", *args], capture_output=True)
        self.report("macstrap keychain", "set")

    def deliver_items(self):
        if not self.items:
            return
        try:
            unlocked = self.unlock()
            if self.check:
                self.setup()
        except Failed as exc:
            self.report("macstrap keychain", "failed", str(exc))
            return
        for entry in self.items:
            name = entry["name"]
            try:
                self.deliver_item(name, entry, unlocked)
            except Failed as exc:
                self.report(name, "failed", str(exc))
        if not self.check:
            try:
                self.setup()
            except Failed as exc:
                self.report("macstrap keychain", "failed", str(exc))

    def deliver_item(self, name, entry, unlocked):
        if not os.path.exists(KEYCHAIN):
            self.report(name, "missing", "keychain")
            return
        if not unlocked:
            r = security("find-generic-password", "-a", name, "-s", name, KEYCHAIN)
            self.report(name, "present" if r.returncode == 0 else "missing", "keychain")
            return
        found = read_item(name, KEYCHAIN)
        if any(self.same(value, entry) for value in found):
            self.report(name, "ok", "keychain")
        elif self.check:
            self.report(name, "differs" if found else "missing", "keychain")
        else:
            write_item(name, base64.b64decode(entry["data"]), KEYCHAIN)
            self.report(name, "set", "keychain")

    # -- Files -------------------------------------------------------------

    def deliver_files(self):
        if not self.files:
            return
        try:
            known = json.loads(read_bytes(STATE) or b"{}")
        except ValueError:
            known = {}
        before = dict(known)
        for entry in self.files:
            try:
                self.deliver_file(entry, known)
            except (Failed, OSError) as exc:
                self.report(entry["name"], "failed", str(exc))
        if known != before and not self.check:
            write_private(STATE, json.dumps(known, indent=2, sort_keys=True).encode())

    def deliver_file(self, entry, known):
        name, dest = entry["name"], entry["dest"]
        path = os.path.join(HOME, dest[2:]) if dest.startswith("~/") else dest
        parts = path.split("/")
        if parts[1] == "Volumes" and not os.path.ismount("/".join(parts[:3])):
            raise Failed("{} is not mounted".format("/".join(parts[:3])))
        if os.path.isdir(path):
            raise Failed(dest + " is a directory")
        current = read_bytes(path)
        if current is not None and self.same(current, entry):
            if os.stat(path).st_mode & 0o777 == 0o600:
                self.report(name, "ok", dest)
            elif self.check:
                self.report(name, "differs", dest + ", readable by others or not writable")
            else:
                os.chmod(path, 0o600)
                self.report(name, "set", dest)
            known[path] = hashlib.sha256(current).hexdigest()
            return
        if current is not None and known.get(path) != hashlib.sha256(current).hexdigest():
            raise Failed(dest + " already exists with other content. Move it away first")
        if self.check:
            self.report(name, "missing" if current is None else "differs", dest)
            return
        data = base64.b64decode(entry["data"])
        write_private(path, data)
        known[path] = hashlib.sha256(data).hexdigest()
        self.report(name, "set", dest)


def main():
    os.umask(0o077)
    target = Target(json.load(sys.stdin))
    target.deliver_items()
    target.deliver_files()
    print("SECRETS:" + json.dumps(target.results))


main()
