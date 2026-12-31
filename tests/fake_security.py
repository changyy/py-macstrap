#!/usr/bin/env python3
"""Stand-in for /usr/bin/security. Keychains are JSON files; never the real ones."""
import json
import os
import shlex
import sys
from pathlib import Path

DB = Path(os.environ["FAKE_SECURITY_DB"])


def load():
    return json.loads(DB.read_text())


def save(state):
    DB.write_text(json.dumps(state))


def opt(args, flag):
    return args[args.index(flag) + 1] if flag in args else None


def key(path):
    return Path(path).name


def run(args, stdin):
    s = load()
    cmd = args[0]
    with open(os.environ["FAKE_SECURITY_LOG"], "a") as log:
        log.write(" ".join(args) + "\n")
    if cmd == "-i":
        code = 0
        for line in stdin.splitlines():
            assert len(line) < 4096
            code = run(shlex.split(line), "")
        return code
    if cmd == "list-keychains":
        if "-s" in args:
            s["list"] = args[args.index("-s") + 1:]
            save(s)
        for k in s["list"]:
            print(f'    "{k}"')
        return 0
    if cmd == "dump-keychain":
        for name, (acct, _) in s["chains"][key(args[1])]["items"].items():
            print(f'keychain: "x"\nclass: "genp"\n    "acct"<blob>="{acct}"\n'
                  f'    "svce"<blob>="{name}"')
        return 0
    name = key(args[-1]) if args[-1].endswith("-db") else "login.keychain-db"
    if cmd == "create-keychain":
        Path(args[-1]).parent.mkdir(parents=True, exist_ok=True)
        Path(args[-1]).touch()
        s["chains"][name] = {"password": stdin.splitlines()[0], "locked": False, "items": {}}
        save(s)
        return 0
    chain = s["chains"].get(name)
    if chain is None:
        return 50
    if cmd == "unlock-keychain":
        if stdin.splitlines()[:1] != [chain["password"]]:
            return 51
        chain["locked"] = False
    elif cmd == "find-generic-password":
        item = chain["items"].get(opt(args, "-s"))
        if not item or item[0] != opt(args, "-a"):
            return 44
        if "-w" in args or "-g" in args:
            if chain["locked"]:
                return 36
            data = bytes.fromhex(item[1])
            plain = data.decode("ascii", "replace").isprintable() and data.isascii()
            if "-w" in args:
                print(data.decode() if plain else data.hex())
            else:
                print('password: "' + data.decode() + '"' if plain
                      else f'password: 0x{data.hex().upper()}  "..."', file=sys.stderr)
    elif cmd == "delete-generic-password":
        chain["items"].pop(opt(args, "-s"), None)
    elif cmd == "add-generic-password":
        if chain["locked"]:
            return 36
        chain["items"][opt(args, "-s")] = [opt(args, "-a"), opt(args, "-X")]
    save(s)
    return 0


sys.exit(run(sys.argv[1:], "" if sys.stdin.isatty() else sys.stdin.read()))
