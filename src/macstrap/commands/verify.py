"""macstrap verify – check which packages are installed on the remote Mac."""

from __future__ import annotations

import getpass
import shlex
import subprocess
import sys
from pathlib import Path

import click
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from macstrap import macos as macos_prefs
from macstrap import delivery, gitsetup, mobile, screensharing, tunnel, xcode
from macstrap.commands.run import _merge_packages
from macstrap.config import load_settings
from macstrap.store import get_store
from macstrap.volumes import (
    Volume,
    build_check_script,
    build_layout_script,
    parse_check_output,
    parse_layout_output,
)

console = Console()


# ── Shell script builder ────────────────────────────────────────────────────

# (name, check_cmd, version_cmd)
# check_cmd exit 0  → tool is present
# version_cmd output → shown as version string (may be empty)
_TOOL_CHECKS: list[tuple[str, str, str]] = [
    # Use absolute path: /opt/homebrew/bin is NOT in the default SSH PATH
    ("brew",    'test -x /opt/homebrew/bin/brew',
                '/opt/homebrew/bin/brew --version 2>/dev/null | head -1'),
    ("port",    'test -x /opt/local/bin/port',
                '/opt/local/bin/port version 2>/dev/null | head -1'),
    ("nvm",     'test -s "$HOME/.nvm/nvm.sh"',
                'nvm --version 2>/dev/null'),
    ("node",    'command -v node',
                'node --version 2>/dev/null'),
    # Docker Desktop CLI lands in /usr/local/bin (added to PATH in script header)
    ("docker",  'command -v docker',
                'docker --version 2>/dev/null'),
    # /usr/bin/java is a macOS stub that fails at runtime; check Homebrew openjdk
    ("java",    'test -x /opt/homebrew/opt/openjdk/bin/java',
                '/opt/homebrew/opt/openjdk/bin/java -version 2>&1 | head -1'),
    ("python3", 'command -v python3',
                'python3 --version 2>/dev/null'),
]


def _build_check_script(
    packages: dict[str, list], server: dict[str, int] | None = None, automount: bool = False
) -> str:
    """Return a bash script that prints TOOL:/PKG: tagged lines for each check."""
    lines: list[str] = [
        "#!/bin/bash",
        "# Extend PATH: SSH non-interactive sessions only get /usr/bin:/bin etc.",
        'export PATH="/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/opt/local/bin:$PATH"',
        '[ -s "$HOME/.nvm/nvm.sh" ] && source "$HOME/.nvm/nvm.sh" 2>/dev/null',
        "",
        "# --- Tool checks ---",
    ]

    for name, check_cmd, ver_cmd in _TOOL_CHECKS:
        lines += [
            f'if {check_cmd} >/dev/null 2>&1; then',
            f'  _ver=$({ver_cmd})',
            f'  echo "TOOL:{name}:ok:$_ver"',
            f'else',
            f'  echo "TOOL:{name}:missing:"',
            f'fi',
        ]

    lines += ["", "# --- Package checks ---"]

    for pkg in packages.get("macports_packages", []):
        lines += [
            f'if /opt/local/bin/port installed {pkg} 2>/dev/null | grep -q "  {pkg} @"; then',
            f'  echo "PKG:macports:{pkg}:ok"',
            f'else',
            f'  echo "PKG:macports:{pkg}:missing"',
            f'fi',
        ]

    for pkg in packages.get("homebrew_packages", []):
        lines += [
            f'if /opt/homebrew/bin/brew list --formula {pkg} >/dev/null 2>&1; then',
            f'  echo "PKG:brew:{pkg}:ok"',
            f'else',
            f'  echo "PKG:brew:{pkg}:missing"',
            f'fi',
        ]

    for pkg in packages.get("homebrew_casks", []):
        lines += [
            f'if /opt/homebrew/bin/brew list --cask {pkg} >/dev/null 2>&1; then',
            f'  echo "PKG:cask:{pkg}:ok"',
            f'else',
            f'  echo "PKG:cask:{pkg}:missing"',
            f'fi',
        ]

    for pkg in packages.get("npm_global_packages", []):
        lines += [
            f'if npm list -g {pkg} >/dev/null 2>&1; then',
            f'  echo "PKG:npm:{pkg}:ok"',
            f'else',
            f'  echo "PKG:npm:{pkg}:missing"',
            f'fi',
        ]

    for pkg in packages.get("pip_global_packages", []):
        lines += [
            f'if pip3 show {pkg} >/dev/null 2>&1; then',
            f'  echo "PKG:pip:{pkg}:ok"',
            f'else',
            f'  echo "PKG:pip:{pkg}:missing"',
            f'fi',
        ]

    apps = packages.get("appstore_apps", [])
    if apps:
        lines.append('_mas=$(mas list 2>/dev/null </dev/null)')
    for app in apps:
        lines += [
            f'if printf "%s\\n" "$_mas" | grep -qE "^ *{app}( |$)"; then',
            f'  echo "PKG:appstore:{app}:ok"',
            'else',
            f'  echo "PKG:appstore:{app}:missing"',
            'fi',
        ]

    # URLs contain ":", so scripts are reported by index. stdin is redirected
    # because this whole script is itself read from stdin (bash -s).
    for i, item in enumerate(packages.get("script_installs", [])):
        if not item["check"]:
            lines.append(f'echo "PKG:script:{i}:unknown"')
            continue
        lines += [
            f'if /bin/bash -c {shlex.quote(item["check"])} >/dev/null 2>&1 </dev/null; then',
            f'  echo "PKG:script:{i}:ok"',
            'else',
            f'  echo "PKG:script:{i}:missing"',
            'fi',
        ]

    # Distinct values across power sources, e.g. "0" or "0,1"
    for key in server or {}:
        lines.append(
            f'echo "POWER:{key}:$(pmset -g custom </dev/null'
            f""" | awk '$1 == "{key}" {{print $2}}' | sort -u | paste -sd, -)\""""
        )

    if automount:
        lines.append(
            'echo "AUTOMOUNT:$(defaults read /Library/Preferences/SystemConfiguration/autodiskmount'
            ' AutomountDisksWithoutUserLogin 2>/dev/null </dev/null)"'
        )

    return "\n".join(lines) + "\n"


# ── Role filter ─────────────────────────────────────────────────────────────

_PKG_ROLE: dict[str, str] = {
    "macports_packages":   "macports",
    "homebrew_packages":   "homebrew",
    "homebrew_casks":      "homebrew",
    "npm_global_packages": "nvm",
    "pip_global_packages": "pip",
    "appstore_apps":       "appstore",
    "script_installs":     "scripts",
}


def _split_by_role(
    packages: dict[str, list], roles: dict[str, bool]
) -> tuple[dict[str, list], dict[str, int]]:
    """Drop packages whose role is off: `run` would not install them either.

    Returns (packages to check, {role: number of skipped packages}).
    """
    active: dict[str, list] = {}
    skipped: dict[str, int] = {}
    for key, items in packages.items():
        role = _PKG_ROLE[key]
        if roles[role]:
            active[key] = items
        elif items:
            skipped[role] = skipped.get(role, 0) + len(items)
    return active, skipped


# ── Output parsing ──────────────────────────────────────────────────────────

_TOOL_ORDER = [name for name, _, _ in _TOOL_CHECKS]

_PKG_TYPE_META: dict[str, tuple[str, str]] = {
    "macports": ("macports_packages",   "MacPorts"),
    "brew":     ("homebrew_packages",   "Homebrew"),
    "cask":     ("homebrew_casks",      "Homebrew Cask"),
    "npm":      ("npm_global_packages", "npm global"),
    "pip":      ("pip_global_packages", "pip global"),
    "appstore": ("appstore_apps",       "App Store"),
    "script":   ("script_installs",     "Install scripts"),
}
_PKG_TYPE_ORDER = list(_PKG_TYPE_META.keys())


def _parse_output(
    stdout: str,
) -> tuple[dict[str, tuple[bool, str]], dict[tuple[str, str], str]]:
    tool_results: dict[str, tuple[bool, str]] = {t: (False, "") for t in _TOOL_ORDER}
    pkg_results: dict[tuple[str, str], str] = {}

    for line in stdout.splitlines():
        parts = line.split(":", 3)
        if not parts:
            continue
        kind = parts[0]
        if kind == "TOOL" and len(parts) >= 3:
            name, status = parts[1], parts[2]
            ver = parts[3].strip() if len(parts) > 3 else ""
            tool_results[name] = (status == "ok", ver)
        elif kind == "PKG" and len(parts) >= 4:
            ptype, pkg, status = parts[1], parts[2], parts[3]
            pkg_results[(ptype, pkg)] = status

    return tool_results, pkg_results


# ── Rich display ────────────────────────────────────────────────────────────

def _print_results(
    tool_results: dict[str, tuple[bool, str]],
    pkg_results: dict[tuple[str, str], str],
    packages: dict[str, list],
) -> bool:
    """Print verify results. Returns True if any packages are missing."""
    # Tools section
    console.print("[bold]  Tools[/]")
    for name in _TOOL_ORDER:
        ok, ver = tool_results.get(name, (False, ""))
        icon = "[green]✓[/]" if ok else "[dim]✗[/]"
        ver_str = f"[dim]{ver}[/]" if ver else "[dim]not found[/]"
        console.print(f"  {icon}  [cyan]{name:<10}[/] {ver_str}")
    console.print()

    # Packages section
    total = sum(
        len(packages.get(meta[0], [])) for meta in _PKG_TYPE_META.values()
    )

    if total == 0:
        console.print(
            "  [dim]No packages configured – run [cyan]macstrap init[/cyan]"
            " to create package list files.[/]"
        )
        return False

    installed = missing = unknown = 0
    for ptype in _PKG_TYPE_ORDER:
        pkg_key, label = _PKG_TYPE_META[ptype]
        pkgs = packages.get(pkg_key, [])
        if not pkgs:
            continue
        # (display name, status); anything the script did not report is missing
        rows = [
            (p["url"], pkg_results.get((ptype, str(i)), "missing"))
            if ptype == "script"
            else (p, pkg_results.get((ptype, p), "missing"))
            for i, p in enumerate(pkgs)
        ]
        ok_count = sum(1 for _, status in rows if status == "ok")
        console.print(f"[bold]  {label}[/] [dim]({ok_count}/{len(pkgs)})[/]")
        for name, status in rows:
            name = escape(name)
            if status == "ok":
                installed += 1
                console.print(f"  [green]✓[/]  {name}")
            elif status == "unknown":
                unknown += 1
                console.print(f"  [yellow]?[/]  {name}  [dim](no check command)[/]")
            else:
                missing += 1
                console.print(f"  [red]✗[/]  {name}  [red dim](missing)[/]")
        console.print()

    # Summary line
    note = f" [dim]({unknown} cannot be checked)[/]" if unknown else ""
    if missing == 0:
        console.print(f"  [green]✓[/]  {installed} package(s) verified.{note}")
    else:
        console.print(
            f"  [yellow]⚠[/]  {installed} installed, [red bold]{missing} missing[/].{note}"
        )

    return missing > 0


def _print_power(stdout: str, server: dict[str, int]) -> bool:
    """Print power settings. Returns True if any differ from the config."""
    actual = {}
    for line in stdout.splitlines():
        if line.startswith("POWER:"):
            _, key, value = line.split(":", 2)
            actual[key] = value.strip()

    wrong = False
    console.print("[bold]  Power settings[/]")
    for key, want in server.items():
        have = actual.get(key, "")
        if have == str(want):
            console.print(f"  [green]✓[/]  {key} = {want}")
        else:
            wrong = True
            shown = f"is {have}" if have else "not reported by pmset"
            console.print(f"  [red]✗[/]  {key} = {want}  [red dim]({shown})[/]")
    console.print()
    return wrong


def _print_automount(stdout: str) -> bool:
    """Print the external disk setting. Returns True if it is off."""
    enabled = "AUTOMOUNT:1" in stdout.splitlines()
    icon, note = ("[green]✓[/]", "") if enabled else ("[red]✗[/]", "  [red dim](is off)[/]")
    console.print("[bold]  External disks[/]")
    console.print(f"  {icon}  mounted without a desktop login{note}\n")
    return not enabled


def _print_macos(stdout: str, wanted: dict[str, bool]) -> bool:
    """Print macOS preferences. Returns True if any differ from the config."""
    results = macos_prefs.parse_check_output(stdout, wanted)
    console.print("[bold]  macOS preferences[/]")
    for name, ok in results.items():
        want = str(wanted[name]).lower()
        icon, note = ("[green]✓[/]", "") if ok else ("[red]✗[/]", "  [red dim](differs)[/]")
        console.print(f"  {icon}  {name} = {want}{note}")
    console.print()
    return not all(results.values())


def _print_git(stdout: str, git: gitsetup.GitSettings) -> bool:
    """Print Git settings. Returns True if any differ from the config."""
    results = gitsetup.parse_output(stdout, git)
    console.print("[bold]  Git[/]")
    for name, (ok, detail) in results.items():
        value = getattr(git, name)
        want = ", ".join(value) if isinstance(value, list) else value
        icon = "[green]✓[/]" if ok else "[red]✗[/]"
        note = "" if ok else f"  [red dim]({escape(detail)})[/]"
        console.print(f"  {icon}  {name} = {escape(want)}{note}")
    console.print()
    return not all(ok for ok, _ in results.values())


def _print_sdks(
    stdout: str, title: str = "Flutter and Android SDK", prefix: str = "SDK"
) -> bool:
    """Print Flutter, Android SDK or Xcode checks. Returns True if any failed."""
    results = mobile.parse_output(stdout, prefix)
    console.print(f"[bold]  {title}[/]")
    for ok, name, text in results:
        icon = "[green]✓[/]" if ok else "[red]✗[/]"
        console.print(f"  {icon}  {name}  [dim]({escape(text)})[/]")
    console.print()
    return not all(ok for ok, _, _ in results)


def _print_volumes(stdout: str, volumes: dict[str, Volume]) -> bool:
    """Print volume checks. Returns True if any volume is missing or wrong."""
    layout = parse_layout_output(stdout, volumes)
    failed = False
    console.print("[bold]  Volumes[/]")
    for name, result in parse_check_output(stdout, volumes).items():
        lines = [result]
        # Names and folders mean nothing when the disk is missing or the wrong one.
        if result[0] and (volumes[name].name or volumes[name].directories):
            lines += [r for r in layout[name] if not r[1].startswith("found at ")]
        for ok, detail in lines:
            icon = "[green]✓[/]" if ok else "[red]✗[/]"
            console.print(f"  {icon}  {name}  [dim]({escape(detail)})[/]")
            failed = failed or not ok
    console.print()
    return failed


def _print_tunnel(stdout: str) -> bool:
    """Print Cloudflare Tunnel checks. Returns True if any failed."""
    results = tunnel.parse_check_output(stdout)
    console.print("[bold]  Cloudflare Tunnel[/]")
    for ok, detail in results:
        console.print(f"  {'[green]✓[/]' if ok else '[red]✗[/]'}  {escape(detail)}")
    console.print()
    return not all(ok for ok, _ in results)


# ── Click command ───────────────────────────────────────────────────────────

@click.command("verify")
@click.argument("host", required=False)
@click.option("--user", "-u", default=None, help="SSH username.")
@click.option(
    "--dir", "--config", "package_dir",
    multiple=True,
    type=click.Path(exists=True, file_okay=False),
    help="Config directory containing packages-*.txt files (repeatable, default: .).",
)
def cmd_verify(host: str | None, user: str | None, package_dir: tuple[str, ...]) -> None:
    """Verify that packages in packages-*.txt are installed on HOST.

    \b
    Connects to HOST via SSH, runs a check script, and prints a ✓/✗ report
    for every tool and package.  Exits with code 1 if anything is missing.
    Use the same --dir options as macstrap run; packages of disabled roles
    are skipped.

    \b
    Examples:
      macstrap verify
      macstrap verify user-macmini.local
      macstrap verify 192.168.1.100 --user mac-mini
      macstrap verify --dir my-mac-mini --dir my-openclaw-setup 192.168.1.101
    """
    store = get_store()

    # ── Resolve host / user ────────────────────────────────────────────────
    raw_host = host or store.get_target()
    if not raw_host:
        console.print(
            "[red]✗[/]  No host specified and no default target.\n"
            "    Run [cyan]macstrap ssh-auth <host>[/] first."
        )
        raise SystemExit(1)

    user_from_arg: str | None = None
    if "@" in raw_host:
        user_from_arg, effective_host = raw_host.split("@", 1)
    else:
        effective_host = raw_host

    effective_user = (
        user or user_from_arg or store.get_user(effective_host) or getpass.getuser()
    )

    # ── Header ─────────────────────────────────────────────────────────────
    t = Table(show_header=False, box=None, padding=(0, 1))
    t.add_column(style="dim")
    t.add_column()
    t.add_row("host", f"[bold]{effective_host}[/]")
    t.add_row("user", f"[bold]{effective_user}[/]")
    console.print(Panel(t, title="[bold]macstrap verify[/]", border_style="cyan"))
    console.print()

    # ── Build and run check script ─────────────────────────────────────────
    pkg_dirs = [Path(p).resolve() for p in (package_dir or (".",))]
    settings = load_settings(pkg_dirs)
    for warning in settings.warnings:
        console.print(f"[yellow]⚠[/]  {escape(warning)}")
    packages, skipped = _split_by_role(_merge_packages(pkg_dirs), settings.roles)
    for role, count in skipped.items():
        console.print(f"[dim]  {role}: off in settings, {count} package(s) not checked[/]")
    server = settings.server if settings.roles["server"] else {}
    automount = settings.roles["server"] and settings.automount
    chosen = None
    if settings.secrets.keychain or settings.secrets.files:
        chosen = delivery.select(settings.secrets, store)
    script = _build_check_script(packages, server, automount)
    script += build_check_script(settings.volumes)
    script += build_layout_script(settings.volumes)
    script += macos_prefs.build_check_script(settings.macos)
    script += gitsetup.build_script(settings.git)
    script += mobile.build_check_script(settings.mobile)
    script += xcode.build_check_script(settings.xcode)
    script += screensharing.CHECK_SCRIPT
    hostname = settings.tunnel_hostname if settings.roles["cloudflared"] else None
    script += tunnel.build_check_script(hostname)

    console.print("[dim]  Connecting…[/]\n")
    result = subprocess.run(
        [
            "ssh",
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=10",
            f"{effective_user}@{effective_host}",
            "bash -s",
        ],
        input=script,
        capture_output=True,
        text=True,
    )

    if result.returncode != 0 and not result.stdout.strip():
        console.print(f"[red]✗[/]  SSH connection failed:\n{result.stderr}")
        raise SystemExit(1)

    # ── Parse and display ──────────────────────────────────────────────────
    tool_results, pkg_results = _parse_output(result.stdout)
    wrong_power = bool(server) and _print_power(result.stdout, server)
    no_automount = automount and _print_automount(result.stdout)
    wrong_macos = bool(settings.macos) and _print_macos(result.stdout, settings.macos)
    wrong_git = bool(settings.git.declared()) and _print_git(result.stdout, settings.git)
    bad_mobile = bool(settings.mobile.config()) and _print_sdks(result.stdout)
    bad_xcode = bool(settings.xcode.config()) and _print_sdks(result.stdout, "Xcode", "XCODE")
    bad_volume = bool(settings.volumes) and _print_volumes(result.stdout, settings.volumes)
    bad_tunnel = bool(hostname) and _print_tunnel(result.stdout)
    bad_secrets = chosen is not None and delivery.deliver(
        console, effective_host, effective_user, chosen, store.get_pass(effective_host), check=True
    )
    state = screensharing.parse_state(result.stdout)
    icon = {"ok": "[green]✓[/]", "managed": "[green]✓[/]", "off": "[dim]–[/]"}.get(
        state, "[yellow]⚠[/]"
    )
    console.print("[bold]  Screen Sharing (VNC)[/]")
    console.print(f"  {icon}  {screensharing.MESSAGES[state]}\n")
    has_missing = _print_results(tool_results, pkg_results, packages)
    failed = has_missing or wrong_power or no_automount or wrong_macos or wrong_git
    failed = failed or bad_volume or bad_tunnel or bad_secrets or bad_mobile or bad_xcode
    sys.exit(1 if failed else 0)
