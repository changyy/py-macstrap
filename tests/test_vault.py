"""The vault: encryption, delivery to a target, and comparison with settings.toml."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import click
import pytest
from click.testing import CliRunner

from macstrap import delivery
from macstrap.cli import main
from macstrap.commands import vault as vault_cmd
from macstrap.config import SecretSettings, load_settings
from macstrap.store.filesystem import FilesystemStore
from macstrap.vault import Item, Vault, parse_security_password, resolve_path

pytest.importorskip("ansible")

LOGIN_PASSWORD = "log'in \"pw\" $1"


class MemoryStore(FilesystemStore):
    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value, label=""):
        self.data[key] = value

    def delete(self, key):
        self.data.pop(key, None)


@pytest.fixture
def store(monkeypatch, tmp_path):
    s = MemoryStore()
    monkeypatch.setattr(vault_cmd, "get_store", lambda: s)
    monkeypatch.delenv("MACSTRAP_VAULT", raising=False)
    monkeypatch.chdir(tmp_path)
    return s


@pytest.fixture
def mac(tmp_path, monkeypatch):
    """A target with a fake keychain, reached without SSH."""
    home, fakebin, log = tmp_path / "home", tmp_path / "bin", tmp_path / "security.log"
    (home / "Library/Keychains").mkdir(parents=True)
    fakebin.mkdir()
    db = tmp_path / "db.json"
    login = str(home / "Library/Keychains/login.keychain-db")
    db.write_text(json.dumps({"list": [login], "chains": {
        "login.keychain-db": {"password": LOGIN_PASSWORD, "locked": True, "items": {}}}}))
    fake = Path(__file__).parent / "fake_security.py"
    for name, body in (("security", f'exec "{sys.executable}" "{fake}" "$@"'),
                       ("launchctl", f'echo "launchctl $*" >> "{log}"')):
        (fakebin / name).write_text(f"#!/bin/bash\n{body}\n")
        (fakebin / name).chmod(0o755)
    log.touch()
    monkeypatch.setenv("FAKE_SECURITY_DB", str(db))
    monkeypatch.setenv("FAKE_SECURITY_LOG", str(log))
    monkeypatch.setenv("PATH", f"{fakebin}:{os.environ['PATH']}")

    class Mac:
        def __init__(self):
            self.home, self.log, self.db = home, log, db

        def state(self):
            return json.loads(db.read_text())

        def lock(self):  # what a new SSH session sees
            s = self.state()
            for chain in s["chains"].values():
                chain["locked"] = True
            db.write_text(json.dumps(s))

        def send(self, chosen, password=LOGIN_PASSWORD, check=False):
            self.lock()
            script = Path(delivery.__file__).parent / "remote_secrets.py"
            r = subprocess.run(
                [sys.executable, "-c", script.read_text()],
                input=delivery.build_payload(chosen, password, check),
                env={**os.environ, "HOME": str(home)}, capture_output=True, text=True,
            )
            results = delivery.parse_output(r.stdout)
            assert results is not None, r.stderr
            return {x["name"]: x["state"] for x in results}, results

    return Mac()


def cli(*args, stdin=None):
    return CliRunner().invoke(main, ["vault", *args], input=stdin)


# ── File ──────────────────────────────────────────────────────────────────

def test_init_set_list_show(store, tmp_path):
    assert cli("init").exit_code == 0
    path = tmp_path / ".vault"
    before = path.read_bytes()
    assert cli("init").exit_code == 1  # never replaces a vault
    assert path.read_bytes() == before
    assert cli("set", "demo-token", stdin="s3cret-value\n").exit_code == 0
    (tmp_path / "k").write_bytes(b"\x00\xffkey\n")
    assert cli("add-file", "demo-key", "k").exit_code == 0

    raw = path.read_text()
    assert raw.startswith("$ANSIBLE_VAULT;1.2;AES256;macstrap-")
    assert "demo" not in raw and "s3cret" not in raw
    assert path.stat().st_mode & 0o777 == 0o600
    listed = cli("list").output
    assert "demo-token" in listed and "demo-key" in listed and "s3cret" not in listed
    assert "s3cret-value" in cli("show", "demo-token").output
    assert cli("show", "demo-key").exit_code == 1  # not text
    assert cli("show", "demo-key", "-o", "out").exit_code == 0
    assert (tmp_path / "out").read_bytes() == b"\x00\xffkey\n"
    assert (tmp_path / "out").stat().st_mode & 0o777 == 0o600
    assert cli("show", "demo-key", "-o", "out").exit_code == 1
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".vault")] == [".vault"]


def test_set_does_not_replace_silently(store):
    cli("init")
    cli("set", "a", stdin="one")
    assert "--replace" in cli("set", "a", stdin="two").output
    assert "one" in cli("show", "a").output
    assert cli("set", "a", "--replace", stdin="two").exit_code == 0
    assert "two" in cli("show", "a").output
    assert cli("set", "b", stdin="").exit_code == 1
    assert cli("set", "bad name", stdin="x").exit_code == 1
    assert "add-file" in cli("set", "long", stdin="x" * 1801).output
    assert cli("remove", "a").exit_code == 0
    assert cli("remove", "a").exit_code == 1


def test_only_init_creates_a_vault(store, tmp_path):
    r = cli("set", "a", stdin="x")
    assert r.exit_code == 1 and "No vault at" in r.output
    assert not (tmp_path / ".vault").exists()


def test_path_order(store, tmp_path, monkeypatch):
    assert resolve_path(None) == Path.cwd() / ".vault"
    assert resolve_path(None, tmp_path / "s") == tmp_path / "s"
    monkeypatch.setenv("MACSTRAP_VAULT", str(tmp_path / "e"))
    assert resolve_path(None, tmp_path / "s") == tmp_path / "e"
    assert resolve_path("o", tmp_path / "s") == Path.cwd() / "o"


def test_restore_key(store, tmp_path):
    cli("init")
    cli("set", "a", stdin="one")
    key = cli("backup-key", "--print").output.splitlines()[-1]
    store.data.clear()
    assert "restore-key" in cli("show", "a").output
    assert cli("restore-key", stdin="0" * 64 + "\n").exit_code == 1
    assert store.data == {}
    assert cli("restore-key", stdin=key + "\n").exit_code == 0
    assert "one" in cli("show", "a").output


def test_import(store, mac, monkeypatch):
    monkeypatch.setattr(vault_cmd.sys, "platform", "darwin")
    s = mac.state()
    s["chains"]["login.keychain-db"].update(locked=False, items={
        "demo-a": ["demo-a", b"one".hex()], "demo-b": ["demo-b", "密碼".encode().hex()],
        "demo-c": ["somebody", b"x".hex()], "other": ["other", b"x".hex()]})
    mac.db.write_text(json.dumps(s))
    cli("init")
    r = cli("import", "--prefix", "demo-", stdin="n\n")
    assert "2 new" in r.output and "account differs" in r.output and "other" not in r.output
    assert "0 item(s)" in cli("list").output
    assert cli("import", "--prefix", "demo-", "--yes").exit_code == 0
    assert "密碼" in cli("show", "demo-b").output
    assert "2 same" in cli("import", "--prefix", "demo-").output


@pytest.fixture
def conflict(store, mac, monkeypatch):
    """The keychain has new values for a-1, a-2 and b-1, and one unsupported name."""
    monkeypatch.setattr(vault_cmd.sys, "platform", "darwin")
    monkeypatch.setattr(vault_cmd, "_can_ask", lambda: True)
    s = mac.state()
    names = ("a-1", "a-2", "b-1", "b-new", "a odd")
    s["chains"]["login.keychain-db"].update(
        locked=False, items={n: [n, f"fresh-{n}".encode().hex()] for n in names})
    mac.db.write_text(json.dumps(s))
    cli("init")
    for name in ("a-1", "a-2", "b-1"):
        cli("set", name, stdin="old")

    def values():
        vault = Vault.open(Path(".vault"), store)
        return {n: i.data.decode().removeprefix("fresh-") for n, i in vault.items.items()}
    return values


BOTH = ("import", "--prefix", "a", "--prefix", "b-")
OLD = {"a-1": "old", "a-2": "old", "b-1": "old"}


def test_import_asks_for_each_conflict(conflict):
    # skip a-1; a-2 under a new name (taken, invalid, free); replace b-1; save
    r = cli(*BOTH, stdin="s\nn\nb-new\nbad name\na-2-mac\nr\ny\n")
    assert r.exit_code == 0, r.output
    assert "already used" in r.output and "Invalid name" in r.output
    assert "1 skipped: unsupported name" in r.output and "fresh" not in r.output
    assert conflict() == {**OLD, "a-2-mac": "a-2", "b-1": "b-1", "b-new": "b-new"}


@pytest.mark.parametrize("answers, expected", [
    ("sa\ny\n", {**OLD, "b-new": "b-new"}),
    ("s\nra\ny\n", {"a-1": "old", "a-2": "a-2", "b-1": "b-1", "b-new": "b-new"}),
    ("r\nq\n", OLD),
    ("ra\nn\n", OLD),
    ("r\n", OLD),  # input ends half way
])
def test_import_conflicts_all_or_nothing(conflict, answers, expected):
    cli(*BOTH, stdin=answers)
    assert conflict() == expected


def test_import_without_questions(conflict, monkeypatch):
    r = cli(*BOTH, "--dry-run", "--on-conflict", "replace")
    assert r.exit_code == 0 and "3 replace" in r.output and conflict() == OLD
    assert "3 differs" in cli(*BOTH, "--dry-run").output and conflict() == OLD
    assert cli(*BOTH, "--replace", "--on-conflict", "skip").exit_code == 1
    assert cli(*BOTH, "--yes").exit_code == 0
    assert conflict() == {**OLD, "b-new": "b-new"}
    monkeypatch.setattr(vault_cmd, "_can_ask", lambda: False)
    assert "3 differs, kept" in cli(*BOTH, "--on-conflict", "ask").output
    assert cli(*BOTH, "--replace", "--yes").exit_code == 0
    assert conflict() == {n: n for n in (*OLD, "b-new")}


def test_import_suffix(conflict):
    r = cli(*BOTH, "--prefix", "zz-", "--suffix", "-1", "--suffix", "-new", "--dry-run")
    assert "2 differs" in r.output and "1 new" in r.output and "a-2" not in r.output
    assert "No matches for --prefix zz-" in r.output
    assert cli("import", "--prefix", "a", "--suffix", "").exit_code == 1


def test_parse_security_password():
    assert parse_security_password('password: "a"b"\n') == b'a"b'
    assert parse_security_password('password: 0xE5AF86  "\\345"\n') == "密".encode()
    assert parse_security_password("nothing") is None


# ── Settings ──────────────────────────────────────────────────────────────

def test_settings_merge(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for d, text in (
        (a, '[secrets]\nvault = "../v"\nkeychain = ["x"]\n[secrets.files]\nk = "~/.ssh/a"\n'),
        (b, '[secrets]\nkeychain = ["x", "y-*"]\nkeychains = 1\n[secrets.files]\nk = "~/.ssh/b"\n'),
    ):
        d.mkdir()
        (d / "settings.toml").write_text(text)
    s = load_settings([a, b])
    assert s.secrets.keychain == ["x", "y-*"]
    assert s.secrets.files == {"k": "~/.ssh/b"}
    assert s.secrets.vault == a / "../v"
    assert "did you mean 'keychain'?" in s.warnings[0]
    for bad in ('[secrets]\nkeychain = "x"', '[secrets.files]\nk = "x"',
                '[secrets.files]\nk = "~/../x"', '[secrets.files]\na = "/x"\nb = "/x"'):
        (b / "settings.toml").write_text(bad)
        with pytest.raises(click.ClickException):
            load_settings([b])


def test_check_compares_both_ways(store, tmp_path):
    cli("init")
    for name in ("app-a-1", "app-a-2", "spare"):
        cli("set", name, stdin="value-x")
    for d, text in (("p/one", '[secrets]\nkeychain = ["app-a-*"]\n'), ("p/two", "[roles]\n")):
        (tmp_path / d).mkdir(parents=True)
        (tmp_path / d / "settings.toml").write_text(text)
    r = cli("check", "p")
    assert r.exit_code == 0, r.output
    assert "one/settings.toml" in r.output and "value-x" not in r.output
    assert "3 in the vault, 1 not used, 0 missing" in r.output
    assert "[secrets]" in r.output
    (tmp_path / "p/two/settings.toml").write_text(
        '[secrets]\nkeychain = ["gone", "app-b-*"]\n[secrets.files]\nspare = "~/x"\n')
    r = cli("check", "p")
    assert r.exit_code == 1
    assert "0 not used, 2 missing" in r.output


def test_select_stops_when_something_is_missing(store):
    cli("init")
    cli("set", "a", stdin="x")
    with pytest.raises(click.ClickException, match="gone") as e:
        delivery.select(SecretSettings(keychain=["a", "gone"]), store)
    assert "Nothing was changed" in e.value.message
    Path("k").write_text("k")
    cli("add-file", "f", "k")
    with pytest.raises(click.ClickException, match="secrets.files"):
        delivery.select(SecretSettings(keychain=["f"]), store)
    chosen = delivery.select(SecretSettings(keychain=["a"], files={"f": "~/f"}), store)
    assert set(chosen.keychain) == {"a"} and chosen.files["f"][0] == "~/f"


# ── Delivery ──────────────────────────────────────────────────────────────

def selection(value=b"tok\"en $x", file=b"KEY\n"):
    return delivery.Selection(
        Path("v"), {"demo": Item("text", value), "wide": Item("text", "密碼".encode())},
        {"key": ("~/.ssh/demo_key", Item("file", file))})


def test_deliver_once(mac):
    states, _ = mac.send(selection(), check=True)
    assert set(states.values()) == {"missing"}
    assert not (mac.home / ".ssh").exists()
    assert "macstrap.keychain-db" not in mac.state()["chains"]

    states, _ = mac.send(selection())
    assert set(states.values()) == {"set"}
    chain = mac.state()["chains"]["macstrap.keychain-db"]
    assert bytes.fromhex(chain["items"]["demo"][1]) == b"tok\"en $x"
    assert [Path(p).name for p in mac.state()["list"]] == [
        "login.keychain-db", "macstrap.keychain-db"]
    key = mac.home / ".ssh/demo_key"
    assert key.read_bytes() == b"KEY\n" and key.stat().st_mode & 0o777 == 0o600
    assert key.parent.stat().st_mode & 0o777 == 0o700
    assert (mac.home / ".local/bin/macstrap-unlock").stat().st_mode & 0o777 == 0o700

    log = mac.log.read_text()
    for check in (False, True):
        states, _ = mac.send(selection(), check=check)
        assert set(states.values()) == {"ok"}
    assert "add-generic-password" not in mac.log.read_text()[len(log):]
    assert "launchctl" not in mac.log.read_text()[len(log):]


def test_no_secret_on_a_command_line(mac):
    mac.send(selection())
    commands = [c for c in mac.log.read_text().splitlines() if not c.startswith("add-")]
    password = mac.state()["chains"]["macstrap.keychain-db"]["password"]
    # `add-generic-password` lines come from stdin of `security -i`
    assert not any(password in c or LOGIN_PASSWORD in c for c in commands)


def test_changed_value_is_replaced(mac):
    mac.send(selection())
    changed = selection(b"new", b"NEW\n")
    states, _ = mac.send(changed, check=True)
    assert (states["demo"], states["wide"], states["key"]) == ("differs", "ok", "differs")
    states, _ = mac.send(changed)
    assert (states["demo"], states["wide"], states["key"]) == ("set", "ok", "set")
    assert (mac.home / ".ssh/demo_key").read_bytes() == b"NEW\n"


def test_foreign_file_is_never_replaced(mac):
    (mac.home / ".ssh").mkdir()
    (mac.home / ".ssh/demo_key").write_text("mine")
    states, results = mac.send(selection())
    assert states["key"] == "failed" and states["demo"] == "set"
    assert (mac.home / ".ssh/demo_key").read_text() == "mine"
    assert delivery.print_results(vault_cmd.console, results) is True


def test_unmounted_volume_is_refused(mac):
    chosen = delivery.Selection(
        Path("v"), files={"k": ("/Volumes/macstrap-no-such-disk/k", Item("file", b"x"))})
    states, results = mac.send(chosen)
    assert states["k"] == "failed" and "not mounted" in results[0]["detail"]


def test_wrong_or_unknown_login_password(mac):
    states, _ = mac.send(selection(), password="nope")
    assert states["macstrap keychain"] == "failed" and states["key"] == "set"
    mac.send(selection())
    states, _ = mac.send(selection(), password=None, check=True)
    assert states["demo"] == "present"


def test_check_payload_has_no_values():
    text = delivery.build_payload(selection(b"plainvalue"), None, True)
    assert '"data"' not in text and "plainvalue" not in text


def test_damaged_vault_is_reported(store, tmp_path):
    cli("init")
    path = tmp_path / ".vault"
    lines = path.read_text().splitlines()
    lines[1] = "00" + lines[1][2:]
    path.write_text("\n".join(lines))
    with pytest.raises(click.ClickException, match="wrong key or damaged"):
        Vault.open(path, store)
