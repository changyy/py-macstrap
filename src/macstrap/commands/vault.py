"""macstrap vault – keep passwords, tokens and key files in one encrypted file."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import click
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from macstrap.compat import require_remote
from macstrap.config import load_secrets
from macstrap.delivery import match_names, missing_names
from macstrap.store import get_store
from macstrap.vault import (
    MAX_KEYCHAIN_BYTES,
    Item,
    Vault,
    check_name,
    is_key,
    parse_security_password,
    resolve_path,
)

console = Console()
# Messages go to stderr so that `show` prints nothing but the value.
notes = Console(stderr=True)

vault_option = click.option(
    "--vault", "vault_path", default=None, type=click.Path(dir_okay=False),
    help="Vault file (default: $MACSTRAP_VAULT, then .vault in the current directory).",
)


def _path(option: str | None) -> Path:
    path = resolve_path(option)
    notes.print(f"[dim]vault: {escape(str(path))}[/]", soft_wrap=True)
    return path


def _open(option: str | None) -> Vault:
    require_remote()
    return Vault.open(_path(option), get_store())


def _put(vault: Vault, name: str, item: Item, replace: bool) -> None:
    old = vault.items.get(name)
    if old == item:
        notes.print(f"[green]✓[/]  {escape(name)} is already stored with this value")
        return
    if old and not replace:
        raise click.ClickException(f"'{name}' already exists. Use --replace to change it.")
    vault.items[name] = item
    vault.save()
    notes.print(f"[green]✓[/]  {escape(name)} {'replaced' if old else 'stored'}")


@click.group("vault")
def vault_group() -> None:
    """Keep passwords, tokens and key files in one encrypted file.

    \b
    macstrap vault init                       create .vault and its key
    macstrap vault set NAME                   store a text value
    macstrap vault add-file NAME FILE         store a file
    macstrap vault import --prefix PREFIX     copy items from the login keychain
    macstrap vault check [DIR]                compare with settings.toml files

    \b
    Declare in settings.toml what each Mac needs, then run `macstrap run`.
    """


@vault_group.command("init")
@vault_option
def cmd_vault_init(vault_path: str | None) -> None:
    """Create an empty vault and store its key on this machine."""
    require_remote()
    path = _path(vault_path)
    Vault.create(path, get_store())
    notes.print("[green]✓[/]  Vault created. Its key is in this machine's credential store.\n")
    notes.print("    Back up the key now; without it the vault cannot be opened elsewhere:")
    notes.print("    [cyan]macstrap vault backup-key[/]")
    inside = subprocess.run(
        ["git", "-C", str(path.parent), "rev-parse", "--is-inside-work-tree"],
        capture_output=True, text=True,
    ) if _has("git") else None
    if inside and inside.stdout.strip() == "true":
        notes.print(
            "\n[yellow]⚠[/]  This directory is in a git repository. "
            "Commit the vault only if the repository is private."
        )


def _has(command: str) -> bool:
    return shutil.which(command) is not None


@vault_group.command("set")
@click.argument("name")
@click.option("--replace", is_flag=True, help="Change an existing value.")
@vault_option
def cmd_vault_set(name: str, replace: bool, vault_path: str | None) -> None:
    """Store a text value. Asks for it, or reads it from a pipe."""
    vault = _open(vault_path)
    check_name(name)
    if sys.stdin.isatty():
        value = click.prompt(f"  value for {name}", hide_input=True, err=True)
    else:
        value = click.get_text_stream("stdin").read().rstrip("\r\n")
    if not value:
        raise click.ClickException("The value is empty. Nothing was changed.")
    data = value.encode()
    if len(data) > MAX_KEYCHAIN_BYTES:
        raise click.ClickException(
            f"Longer than {MAX_KEYCHAIN_BYTES} bytes, too long for a keychain. Use add-file."
        )
    _put(vault, name, Item("text", data), replace)


@vault_group.command("add-file")
@click.argument("name")
@click.argument("file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--replace", is_flag=True, help="Change an existing file.")
@vault_option
def cmd_vault_add_file(name: str, file: Path, replace: bool, vault_path: str | None) -> None:
    """Store the content of FILE. The original file is left alone."""
    vault = _open(vault_path)
    _put(vault, check_name(name), Item("file", file.read_bytes()), replace)


@vault_group.command("list")
@vault_option
def cmd_vault_list(vault_path: str | None) -> None:
    """List names, never values."""
    vault = _open(vault_path)
    for name, item in sorted(vault.items.items()):
        console.print(f"  {escape(name)}  [dim]({item.kind})[/]", soft_wrap=True)
    notes.print(f"[dim]{len(vault.items)} item(s)[/]")


@vault_group.command("show")
@click.argument("name")
@click.option("--output", "-o", type=click.Path(path_type=Path), help="Write to a new file.")
@vault_option
def cmd_vault_show(name: str, output: Path | None, vault_path: str | None) -> None:
    """Print one value."""
    vault = _open(vault_path)
    if name not in vault.items:
        raise click.ClickException(f"'{name}' is not in the vault")
    data = vault.items[name].data
    if output:
        try:
            output.touch(mode=0o600, exist_ok=False)
        except FileExistsError as exc:
            raise click.ClickException(f"{output} already exists") from exc
        output.write_bytes(data)
        notes.print(f"[green]✓[/]  Written to {escape(str(output))}")
        return
    try:
        text = data.decode()
    except UnicodeDecodeError as exc:
        raise click.ClickException(f"'{name}' is not text. Use --output FILE.") from exc
    click.echo(text, nl=not text.endswith("\n"))


@vault_group.command("remove")
@click.argument("name")
@vault_option
def cmd_vault_remove(name: str, vault_path: str | None) -> None:
    """Remove one item from the vault. Macs that already have it keep it."""
    vault = _open(vault_path)
    if name not in vault.items:
        raise click.ClickException(f"'{name}' is not in the vault")
    del vault.items[name]
    vault.save()
    notes.print(f"[green]✓[/]  {escape(name)} removed")


# ── Import from the login keychain ─────────────────────────────────────────

def _keychain_names(prefixes: tuple[str, ...]) -> tuple[list[str], list[str]]:
    """Return (names whose account equals the service, other matching services)."""
    out = subprocess.run(
        ["security", "dump-keychain", "login.keychain-db"], capture_output=True, text=True,
        errors="replace",
    ).stdout  # without -d this holds no passwords
    names: set[str] = set()
    other: set[str] = set()
    for block in out.split("\nkeychain: "):
        if 'class: "genp"' not in block:
            continue
        fields = {}
        for line in block.splitlines():
            for key in ("acct", "svce"):
                start = f'    "{key}"<blob>="'
                if line.startswith(start) and line.endswith('"'):
                    fields[key] = line[len(start):-1]
        service = fields.get("svce", "")
        if service.startswith(prefixes):
            (names if fields.get("acct") == service else other).add(service)
    return sorted(names), sorted(other - names)


def _keychain_value(name: str) -> bytes | None:
    r = subprocess.run(
        ["security", "find-generic-password", "-a", name, "-s", name, "-g", "login.keychain-db"],
        capture_output=True, text=True,
    )
    return parse_security_password(r.stderr) if r.returncode == 0 else None


def _can_ask() -> bool:
    return sys.stdin.isatty()


def _resolve_conflicts(conflicts: dict[str, Item], taken: set[str]) -> dict[str, Item]:
    """Ask what to do with each item whose value differs. Never shows values."""
    chosen: dict[str, Item] = {}
    console.print(
        f"\n  {len(conflicts)} item(s) have a different value in the vault.\n"
        "  [dim]s = skip, r = replace, n = store under a new name,\n"
        "  sa = skip all remaining, ra = replace all remaining, q = quit without saving[/]"
    )
    answers = click.Choice(["s", "r", "n", "sa", "ra", "q"])
    for_all = ""
    for name, item in conflicts.items():
        answer = for_all or click.prompt(f"  {name}", type=answers, default="s")
        if answer == "q":
            console.print("  Nothing was saved.")
            raise SystemExit(1)
        if answer in ("sa", "ra"):
            for_all = answer = answer[0]
        if answer == "r":
            chosen[name] = item
        elif answer == "n":
            chosen[_ask_new_name(taken | set(chosen))] = item
    return chosen


def _ask_new_name(taken: set[str]) -> str:
    while True:
        name: str = click.prompt("    New name")
        try:
            check_name(name)
        except click.ClickException as e:
            console.print(f"    {escape(e.message)}")
            continue
        if name not in taken:
            return name
        console.print(f"    '{escape(name)}' is already used.")


@vault_group.command("import")
@click.option("--prefix", multiple=True, required=True, help="Start of the names (repeatable).")
@click.option("--suffix", multiple=True, help="Only names that also end like this (repeatable).")
@click.option(
    "--on-conflict", type=click.Choice(["ask", "skip", "replace"]), default=None,
    help="When the vault has a different value. Default: ask, or skip with --yes or no terminal.",
)
@click.option("--replace", is_flag=True, help="Same as --on-conflict replace.")
@click.option("--dry-run", is_flag=True, help="Only show what would happen.")
@click.option("--yes", is_flag=True, help="Do not ask before saving.")
@vault_option
def cmd_vault_import(
    prefix: tuple[str, ...], suffix: tuple[str, ...], on_conflict: str | None, replace: bool,
    dry_run: bool, yes: bool, vault_path: str | None,
) -> None:
    """Copy items from this Mac's login keychain. The keychain is not changed.

    Takes names that start with any --prefix and, if given, end with any
    --suffix. Only generic passwords whose account and service are the same
    name. Everything is saved at once at the end, or not at all.
    """
    if sys.platform != "darwin":
        raise click.ClickException("import needs a macOS keychain")
    if not all(prefix) or not all(suffix):
        raise click.ClickException("--prefix and --suffix must not be empty")
    if replace and on_conflict not in (None, "replace"):
        raise click.ClickException(f"--replace contradicts --on-conflict {on_conflict}")
    if replace:
        on_conflict = "replace"
    if on_conflict is None:
        on_conflict = "skip" if yes else "ask"
    if on_conflict == "ask" and not dry_run and not _can_ask():
        on_conflict = "skip"

    vault = _open(vault_path)
    names, other = _keychain_names(prefix)
    if suffix:
        names = [n for n in names if n.endswith(suffix)]
        other = [n for n in other if n.endswith(suffix)]
    counts: dict[str, int] = {}
    changed: dict[str, Item] = {}
    conflicts: dict[str, Item] = {}
    differs = {"ask": "differs", "skip": "differs, kept", "replace": "replace"}[on_conflict]

    def report(name: str, state: str) -> None:
        counts[state] = counts.get(state, 0) + 1
        console.print(f"  {escape(name)}  [dim]({state})[/]", soft_wrap=True)

    for name in names:
        try:
            check_name(name)
        except click.ClickException:
            report(name, "skipped: unsupported name")
            continue
        value = _keychain_value(name)
        old = vault.items.get(name)
        if not value or len(value) > MAX_KEYCHAIN_BYTES:
            report(name, "unreadable")
        elif old is None:
            changed[name] = Item("text", value)
            report(name, "new")
        elif old.data == value:
            report(name, "same")
        else:
            (changed if on_conflict == "replace" else conflicts)[name] = Item("text", value)
            report(name, differs)
    for name in other:
        report(name, "skipped: account differs")
    for start in prefix:
        if not any(n.startswith(start) for n in names + other):
            console.print(f"  [yellow]No matches for --prefix {escape(start)}[/]", soft_wrap=True)
    console.print("\n  " + (", ".join(f"{n} {s}" for s, n in counts.items()) or "No matches"))

    if dry_run:
        console.print("  Dry run, nothing was saved.")
    else:
        if conflicts and on_conflict == "ask":
            changed.update(_resolve_conflicts(conflicts, set(vault.items) | set(names)))
        if changed and (yes or click.confirm(f"  Save {len(changed)} item(s)?")):
            vault.items.update(changed)
            vault.save()
            console.print(f"  [green]✓[/]  {len(changed)} item(s) stored")
    if "unreadable" in counts:
        raise SystemExit(1)


# ── Compare with settings.toml ─────────────────────────────────────────────

@vault_group.command("check")
@click.argument("directory", default=".", type=click.Path(exists=True, file_okay=False))
@vault_option
def cmd_vault_check(directory: str, vault_path: str | None) -> None:
    """Compare the vault with every settings.toml below DIRECTORY.

    Shows where each item is used, items that no file uses, and names that are
    declared but not in the vault. Exits with code 1 only for the last case.
    Never prints values and does not connect to any Mac.
    """
    vault = _open(vault_path)
    root = Path(directory)
    names = list(vault.items)
    used: dict[str, list[str]] = {name: [] for name in names}
    missing: list[tuple[str, str]] = []
    found = 0
    for path in sorted(root.rglob("settings.toml")):
        relative = path.relative_to(root)
        if any(part.startswith(".") for part in relative.parts):
            continue
        wanted = load_secrets(path)
        if not (wanted.keychain or wanted.files):
            continue
        found += 1
        for name in missing_names(wanted, names):
            missing.append((name, str(relative)))
        here = {n for pattern in wanted.keychain for n in match_names(pattern, names)}
        for name in sorted(here | (set(wanted.files) & set(names))):
            used[name].append(str(relative))

    table = Table(box=None, padding=(0, 1), show_header=False)
    for name, where in sorted(used.items()):
        if where:
            table.add_row("[green]✓[/]", escape(name), f"[dim]{escape(', '.join(where))}[/]")
    for name, where in sorted(used.items()):
        if not where:
            table.add_row("[yellow]–[/]", escape(name), "[yellow]not used by any settings.toml[/]")
    for name, file in missing:
        note = f"[red]not in the vault[/] [dim]({escape(file)})[/]"
        table.add_row("[red]✗[/]", escape(name), note)
    console.print(table)
    unused = sum(1 for where in used.values() if not where)
    console.print(
        f"\n  {len(names)} in the vault, {unused} not used, {len(missing)} missing "
        f"[dim]({found} settings.toml with \\[secrets])[/]"
    )
    if missing:
        raise SystemExit(1)


# ── Key backup ─────────────────────────────────────────────────────────────

def _clipboard(text: str) -> None:
    subprocess.run(["pbcopy"], input=text, text=True, check=True)


@vault_group.command("backup-key")
@click.option("--print", "print_key", is_flag=True, help="Print the key instead of copying it.")
@vault_option
def cmd_vault_backup_key(print_key: bool, vault_path: str | None) -> None:
    """Copy the key to the clipboard so you can keep it in a password manager."""
    vault = _open(vault_path)
    if print_key:
        click.echo(vault.key)
        return
    if not _has("pbcopy"):
        raise click.ClickException("No clipboard here. Use --print.")
    _clipboard(vault.key)
    notes.print(
        "[green]✓[/]  Key copied. Save it in your password manager together with this name:\n"
        f"    [bold]{vault.id}[/]\n"
    )
    pasted = click.prompt(
        "  Paste it back from the password manager to check it (Enter to skip)",
        hide_input=True, default="", show_default=False, err=True,
    ).strip()
    _clipboard("")
    if pasted and pasted != vault.key:
        raise click.ClickException("That is not the key of this vault. Run backup-key again.")
    notes.print(
        ("[green]✓[/]  The backup is correct. " if pasted else "Not checked. ")
        + "The clipboard was cleared."
    )


@vault_group.command("restore-key")
@vault_option
def cmd_vault_restore_key(vault_path: str | None) -> None:
    """Store the backed-up key on this machine, for example on a new Mac."""
    require_remote()
    path = _path(vault_path)
    vault_id = Vault.read_id(path)
    key = click.prompt(f"  key for {vault_id}", hide_input=True, err=True).strip()
    if not is_key(key):
        raise click.ClickException("That is not a vault key (64 characters, 0-9 and a-f)")
    Vault.open(path, get_store(), key=key).store_key(get_store())
    notes.print("[green]✓[/]  The key opens this vault and is stored")
