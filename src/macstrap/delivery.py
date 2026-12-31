"""Send the declared secrets from the vault to a target Mac over SSH."""

from __future__ import annotations

import base64
import fnmatch
import hashlib
import hmac
import json
import secrets
import shlex
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import click
from rich.console import Console
from rich.markup import escape

from macstrap.config import SecretSettings
from macstrap.store import BaseStore
from macstrap.vault import MAX_KEYCHAIN_BYTES, Item, Vault, resolve_path


@dataclass
class Selection:
    """The vault items one Mac needs."""

    vault_path: Path
    keychain: dict[str, Item] = field(default_factory=dict)
    files: dict[str, tuple[str, Item]] = field(default_factory=dict)  # name → (dest, item)


def match_names(pattern: str, names: list[str]) -> list[str]:
    """Names a `keychain` entry refers to; `*` may be used as a wildcard."""
    if "*" in pattern:
        return fnmatch.filter(sorted(names), pattern)
    return [pattern] if pattern in names else []


def missing_names(wanted: SecretSettings, names: list[str]) -> list[str]:
    entries = [*wanted.keychain, *wanted.files]
    return [entry for entry in dict.fromkeys(entries) if not match_names(entry, names)]


def select(wanted: SecretSettings, store: BaseStore) -> Selection:
    """Look everything up before the target is touched."""
    path = resolve_path(None, wanted.vault)
    vault = Vault.open(path, store)
    missing = missing_names(wanted, list(vault.items))
    if missing:
        raise click.ClickException(
            f"Declared in settings.toml but not in {path}: {', '.join(missing)}\n"
            "Nothing was changed. Add them with 'macstrap vault set' or 'macstrap vault add-file'."
        )
    chosen = Selection(path)
    for pattern in wanted.keychain:
        for name in match_names(pattern, list(vault.items)):
            item = vault.items[name]
            if item.kind == "file" or len(item.data) > MAX_KEYCHAIN_BYTES:
                raise click.ClickException(
                    f"'{name}' is a file or too long for a keychain. "
                    "Declare it in [secrets.files] instead."
                )
            chosen.keychain[name] = item
    for name, dest in wanted.files.items():
        chosen.files[name] = (dest, vault.items[name])
    return chosen


def _entry(name: str, item: Item, salt: str, check: bool) -> dict[str, str]:
    entry = {
        "name": name,
        "digest": hmac.new(salt.encode(), item.data, hashlib.sha256).hexdigest(),
    }
    if not check:  # comparing needs no values
        entry["data"] = base64.b64encode(item.data).decode()
    return entry


def build_payload(chosen: Selection, password: str | None, check: bool) -> str:
    salt = secrets.token_hex(16)
    return json.dumps({
        "check": check,
        "salt": salt,
        "password": password,
        "keychain": [_entry(n, i, salt, check) for n, i in chosen.keychain.items()],
        "files": [
            {**_entry(n, i, salt, check), "dest": dest} for n, (dest, i) in chosen.files.items()
        ],
    })


def remote_command() -> str:
    script = (Path(__file__).parent / "remote_secrets.py").read_text()
    # Without the Command Line Tools /usr/bin/python3 opens a dialog instead of running.
    return (
        "xcode-select -p >/dev/null 2>&1 || { echo 'no Command Line Tools' >&2; exit 1; }; "
        f"exec /usr/bin/python3 -c {shlex.quote(script)}"
    )


def parse_output(stdout: str) -> list[dict[str, str]] | None:
    for line in stdout.splitlines():
        if line.startswith("SECRETS:"):
            results: list[dict[str, str]] = json.loads(line[len("SECRETS:"):])
            return results
    return None


_STATES = {
    "ok":      ("[green]✓[/]", ""),
    "set":     ("[green]✓[/]", "updated"),
    "present": ("[yellow]?[/]", "present, value not compared"),
    "missing": ("[red]✗[/]", "missing"),
    "differs": ("[red]✗[/]", "differs"),
    "failed":  ("[red]✗[/]", ""),
}


def print_results(console: Console, results: list[dict[str, str]], preview: bool = False) -> bool:
    """Print one line per item. Returns True if anything is missing, wrong or failed."""
    console.print("[bold]  Secrets[/]")
    for r in results:
        icon, note = _STATES[r["state"]]
        if preview and r["state"] in ("missing", "differs"):
            icon, note = "[yellow]→[/]", "would be updated"
        text = ", ".join(t for t in (r["detail"], note) if t)
        suffix = f"  [dim]({escape(text)})[/]" if text else ""
        console.print(f"  {icon}  {escape(r['name'])}{suffix}")
    if any(r["state"] == "present" for r in results):
        console.print("  [dim]Run 'macstrap ssh-auth' first to compare values as well.[/]")
    console.print()
    bad = {"failed"} if preview else {"failed", "missing", "differs"}
    return any(r["state"] in bad for r in results)


def deliver(
    console: Console, host: str, user: str, chosen: Selection, password: str | None,
    check: bool, preview: bool = False,
) -> bool:
    """Send (or with `check`, only compare). Returns True on failure."""
    result = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", f"{user}@{host}",
         remote_command()],
        input=build_payload(chosen, password, check), capture_output=True, text=True,
    )
    results = parse_output(result.stdout)
    if results is None:
        # Only the last line: a traceback could hold values.
        last = (result.stderr.strip().splitlines() or ["no output"])[-1]
        console.print(f"[red]✗[/]  Could not process the secrets on {host}: {escape(last)}\n")
        return True
    return print_results(console, results, preview)
