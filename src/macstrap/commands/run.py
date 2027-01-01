"""macstrap run – apply setup to a remote Mac via SSH + Ansible."""

from __future__ import annotations

import getpass
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import click
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from macstrap import delivery, gitsetup, mobile, screensharing, tunnel, xcode
from macstrap import macos as macos_prefs
from macstrap.compat import REMOTE_INSTALL_HINT
from macstrap.config import load_settings
from macstrap.store import get_store
from macstrap.volumes import Volume, build_check_script, build_layout_script

console = Console()

# ── Package file helpers ───────────────────────────────────────────────────

def _has_config(path: Path) -> bool:
    return (path / "settings.toml").exists() or any(path.glob("packages-*.txt"))


def _parse_pkg_file(path: Path) -> list[str]:
    """Read a package file, stripping comments and blank lines."""
    if not path.exists():
        return []
    lines = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            lines.append(line)
    return lines


def _parse_appstore_file(path: Path) -> list[str]:
    """Read an App Store package file, extracting IDs from URLs.

    Supports:
      https://apps.apple.com/app/xcode/id497799835
      https://apps.apple.com/tw/app/xcode/id497799835
      497799835          (plain ID)
    """
    if not path.exists():
        return []
    import re
    ids = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        # Try to extract ID from URL
        m = re.search(r'/id(\d+)', line)
        if m:
            ids.append(m.group(1))
        elif line.isdigit():
            ids.append(line)
        # else: skip unrecognised lines
    return ids


def _parse_scripts_file(path: Path) -> list[dict[str, str]]:
    """Read a scripts package file.

    Format: <url> | <check_command>
    Returns list of {"url": ..., "check": ...} dicts.
    """
    if not path.exists():
        return []
    entries = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "|" in line:
            url, check = line.split("|", 1)
            entries.append({"url": url.strip(), "check": check.strip()})
        else:
            entries.append({"url": line.strip(), "check": ""})
    return entries


def _read_packages(pkg_dir: Path) -> dict[str, list]:
    return {
        "macports_packages":   _parse_pkg_file(pkg_dir / "packages-macports.txt"),
        "homebrew_packages":   _parse_pkg_file(pkg_dir / "packages-brew.txt"),
        "homebrew_casks":      _parse_pkg_file(pkg_dir / "packages-brew-casks.txt"),
        "npm_global_packages": _parse_pkg_file(pkg_dir / "packages-npm-global.txt"),
        "pip_global_packages": _parse_pkg_file(pkg_dir / "packages-pip-global.txt"),
        "appstore_apps":       _parse_appstore_file(pkg_dir / "packages-appstore.txt"),
        "script_installs":     _parse_scripts_file(pkg_dir / "packages-scripts.txt"),
    }


def _merge_packages(pkg_dirs: list[Path]) -> dict[str, list]:
    """Merge package files from multiple config dirs while preserving order."""
    merged: dict[str, list] = {
        "macports_packages": [],
        "homebrew_packages": [],
        "homebrew_casks": [],
        "npm_global_packages": [],
        "pip_global_packages": [],
        "appstore_apps": [],
        "script_installs": [],
    }
    seen: dict[str, set[str]] = {k: set() for k in merged}

    for pkg_dir in pkg_dirs:
        current = _read_packages(pkg_dir)
        for key, items in current.items():
            for item in items:
                # script_installs are dicts; use URL as dedup key
                dedup_key = item["url"] if isinstance(item, dict) else item
                if dedup_key not in seen[key]:
                    seen[key].add(dedup_key)
                    merged[key].append(item)
    return merged


# ── Ansible workspace builder ──────────────────────────────────────────────

def _ansible_src() -> Path:
    """Path to the bundled Ansible directory inside this package."""
    import macstrap.ansible as _ansible_pkg  # noqa: PLC0415
    return Path(_ansible_pkg.__file__).parent


def _build_workspace(
    tmp: Path,
    host: str,
    user: str,
    packages: dict[str, list[str]],
    settings: dict[str, bool],
    password: str,
    server: dict[str, int] | None = None,
    volumes: dict[str, Volume] | None = None,
    tunnel_hostname: str | None = None,
    tunnel_token: str | None = None,
    automount: bool = False,
    macos: dict[str, bool] | None = None,
    git: gitsetup.GitSettings | None = None,
    mobile_settings: mobile.MobileSettings | None = None,
    xcode_settings: xcode.XcodeSettings | None = None,
) -> Path:
    """Copy bundled Ansible files to tmp; inject inventory, vars, and password."""
    # 1. Copy bundled playbook + roles
    shutil.copytree(str(_ansible_src()), str(tmp), dirs_exist_ok=True)

    # 2. Dynamic inventory
    inv_dir = tmp / "inventory"
    inv_dir.mkdir(exist_ok=True)
    (inv_dir / "hosts.ini").write_text(
        f"[macmini]\n{host} ansible_user={user}\n"
    )

    # 3. group_vars from package files
    #    Written as plain YAML to avoid pulling in PyYAML directly
    #    (ansible-core already provides it at runtime).
    gv_dir = tmp / "group_vars" / "all"
    gv_dir.mkdir(parents=True, exist_ok=True)

    def _yaml_list(items: list[str]) -> str:
        if not items:
            # Space before [] is required — without it PyYAML parses
            # "key:[]" as a plain scalar string, not an empty list.
            return " []\n"
        # Use JSON string quoting so YAML parsing is always safe
        # (e.g. scoped npm packages like @openai/codex).
        return "\n" + "".join(f"  - {json.dumps(i)}\n" for i in items)

    pkg_yml = "---\n"
    for key, items in packages.items():
        pkg_yml += f"{key}:{_yaml_list(items)}\n"
    (gv_dir / "packages.yml").write_text(pkg_yml)

    # 4. Role enable/disable settings
    settings_yml = "---\n"
    for role, enabled in settings.items():
        settings_yml += f"enable_{role}: {'true' if enabled else 'false'}\n"
    settings_yml += f"macstrap_pmset: {json.dumps(server or {})}\n"
    settings_yml += f"macstrap_automount: {'true' if automount else 'false'}\n"
    settings_yml += f"macstrap_macos: {json.dumps(macos_prefs.items(macos or {}))}\n"
    git = git or gitsetup.GitSettings()
    for name, apply in (("check", False), ("apply", True)):
        git_script = json.dumps(gitsetup.build_script(git, apply))
        settings_yml += f"macstrap_git_{name}: !unsafe {git_script}\n"
    mobile_config = (mobile_settings or mobile.MobileSettings()).config()
    settings_yml += f"macstrap_mobile_config: {json.dumps(mobile_config)}\n"
    settings_yml += f"macstrap_mobile_script: !unsafe {json.dumps(mobile.remote_source())}\n"
    xcode_settings = xcode_settings or xcode.XcodeSettings()
    settings_yml += f"macstrap_xcode_config: {json.dumps(xcode_settings.config())}\n"
    xcode_source = json.dumps(xcode_settings.source or "")
    settings_yml += f"macstrap_xcode_source: !unsafe {xcode_source}\n"
    settings_yml += f"macstrap_xcode_downloads: {json.dumps(xcode.DOWNLOADS)}\n"
    xcode_ssh = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", f"{user}@{host}"]
    settings_yml += f"macstrap_xcode_ssh: {json.dumps(xcode_ssh)}\n"
    for name, text in (("script", xcode.remote_source()), ("copy", xcode.COPY),
                       ("check_source", xcode.CHECK_SOURCE)):
        settings_yml += f"macstrap_xcode_{name}: !unsafe {json.dumps(text)}\n"
    # !unsafe: the script is bash, Ansible must not template it
    volume_script = json.dumps(build_check_script(volumes or {}))
    settings_yml += f"macstrap_volume_script: !unsafe {volume_script}\n"
    layout_script = json.dumps(build_layout_script(volumes or {}))
    settings_yml += f"macstrap_layout_script: !unsafe {layout_script}\n"
    names = {key: v.name for key, v in (volumes or {}).items() if v.name}
    settings_yml += f"macstrap_volume_names: {json.dumps(names)}\n"
    settings_yml += f"macstrap_vnc_script: !unsafe {json.dumps(screensharing.CHECK_SCRIPT)}\n"
    settings_yml += f"macstrap_vnc_messages: {json.dumps(screensharing.MESSAGES)}\n"
    settings_yml += f"macstrap_volume_count: {len(volumes or {})}\n"
    settings_yml += f"macstrap_tunnel_hostname: {json.dumps(tunnel_hostname or '')}\n"
    tunnel_script = json.dumps(tunnel.build_check_script(tunnel_hostname))
    settings_yml += f"macstrap_tunnel_script: !unsafe {tunnel_script}\n"
    settings_yml += f"macstrap_tunnel_has_token: {'true' if tunnel_token else 'false'}\n"
    (gv_dir / "settings.yml").write_text(settings_yml)

    if tunnel_token:
        token_file = tmp / ".cloudflared_token"
        token_file.touch(mode=0o600)
        token_file.write_text(tunnel_token)

    # 5. Become password file (chmod 600)
    pass_file = tmp / ".become_pass"
    pass_file.write_text(password + "\n")
    pass_file.chmod(0o600)

    return pass_file


# ── community.general collection ──────────────────────────────────────────

def _ansible_env() -> dict[str, str]:
    """Hide the DSA deprecation notice ansible-core triggers on every start.

    Only that message is ignored; filters set by the user are kept.
    """
    quiet = "ignore:DSA is deprecated"
    current = os.environ.get("PYTHONWARNINGS")
    return {**os.environ, "PYTHONWARNINGS": f"{current},{quiet}" if current else quiet}


# Used when galaxy.ansible.com is down. Pinned, because the default branch is
# the development version.
_COLLECTION_FALLBACK = (
    "git+https://github.com/ansible-collections/community.general.git,14.1.0"
)


def _ensure_collection() -> None:
    """Install community.general if it is not already present."""
    result = subprocess.run(
        ["ansible-galaxy", "collection", "list", "community.general"],
        capture_output=True,
        text=True,
        env=_ansible_env(),
    )
    if "community.general" not in result.stdout:
        console.print("[dim]  Installing community.general collection (one-time)...[/]")
        install = ["ansible-galaxy", "collection", "install"]
        if subprocess.run([*install, "community.general"], env=_ansible_env()).returncode == 0:
            return
        console.print(
            "\n[yellow]⚠[/]  Ansible Galaxy is not available. Installing from GitHub instead...\n"
        )
        fallback = [*install, "--no-deps", _COLLECTION_FALLBACK]
        if subprocess.run(fallback, env=_ansible_env()).returncode != 0:
            raise click.ClickException(
                "Could not install the community.general collection from Ansible Galaxy or GitHub.\n"
                "The remote Mac was not changed. Check the network connection and run this again."
            )


# ── Cloudflare Tunnel token ────────────────────────────────────────────────

def _get_tunnel_token(host: str, user: str) -> str | None:
    """Return the token to install, or None to keep the one on the target.

    Never saved on this machine. Setting the environment variable also replaces
    an existing token, for example after rotating it.
    """
    given = os.environ.get(tunnel.TOKEN_ENV)
    if given:
        token = tunnel.parse_token(given)
        if not token:
            raise click.ClickException(f"{tunnel.TOKEN_ENV} is not a Cloudflare Tunnel token")
        return token

    probe = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
         "-o", "StrictHostKeyChecking=accept-new", f"{user}@{host}",
         f"test -f {shlex.quote(tunnel.SUPPORT_DIR + '/token')}"],
        stdin=subprocess.DEVNULL, capture_output=True, text=True,
    )
    if probe.returncode != 1:  # already there, or no connection: Ansible reports that
        return None
    console.print(
        "  The Cloudflare Tunnel needs its token once. In the Cloudflare dashboard, open the\n"
        "  tunnel and copy the install command; you can paste the whole line.\n"
    )
    token = tunnel.parse_token(click.prompt("  tunnel token", hide_input=True))
    if not token:
        raise click.ClickException("That is not a Cloudflare Tunnel token. Nothing was changed.")
    return token


# ── Xcode .xip file ────────────────────────────────────────────────────────

def _get_xcode_source(
    settings: xcode.XcodeSettings, given: str | None, host: str, user: str, ask: bool
) -> str | None:
    """Return the .xip file, and ask for it only if the target needs it."""
    source = given or settings.source
    if source and Path(source).is_file():
        return source
    probe = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
         "-o", "StrictHostKeyChecking=accept-new", f"{user}@{host}",
         xcode.version_command(settings)],
        stdin=subprocess.DEVNULL, capture_output=True, text=True,
    )
    # 255: no connection, Ansible reports that
    if probe.returncode == 255 or probe.stdout.strip() == settings.version:
        return source
    if not (ask and sys.stdin.isatty()):
        return source  # the role stops with the download address
    if source:
        console.print(f"[yellow]⚠[/]  There is no {escape(source)}", soft_wrap=True)
    console.print(
        f"  {host} needs Xcode {settings.version}. Download its .xip file on this Mac from\n"
        f"  {xcode.DOWNLOADS}\n  and enter the path, or drag the file into this window.\n",
        soft_wrap=True,
    )
    while True:
        path = xcode.clean_path(click.prompt("  Xcode .xip file"))
        if path.suffix == ".xip" and path.is_file():
            console.print()
            return str(path)
        console.print(f"  [yellow]⚠[/]  Not a .xip file: {escape(str(path))}", soft_wrap=True)


# ── Pretty summary panel ───────────────────────────────────────────────────

def _print_summary(
    host: str,
    user: str,
    config_dirs: list[Path],
    packages: dict[str, list[str]],
    settings: dict[str, bool],
    tags: tuple[str, ...],
    check: bool,
) -> None:
    t = Table(show_header=False, box=None, padding=(0, 1))
    t.add_column(style="dim")
    t.add_column()
    t.add_row("host", f"[bold]{host}[/]")
    t.add_row("user", f"[bold]{user}[/]")
    t.add_row("config", "\n".join(str(d) for d in config_dirs))
    enabled = [r for r, v in settings.items() if v]
    disabled = [r for r, v in settings.items() if not v]
    t.add_row("roles", ", ".join(f"[green]{r}[/]" for r in enabled) or "[dim]none[/]")
    if disabled:
        t.add_row("", ", ".join(f"[dim]{r}[/]" for r in disabled) + " [dim](off)[/]")
    if tags:
        t.add_row("tags", ", ".join(tags))
    if check:
        t.add_row("mode", "[yellow]dry run (--check)[/]")
    for key, items in packages.items():
        if items:
            label = key.replace("_packages", "").replace("_", "-")
            t.add_row(label, f"{len(items)} package(s)")
    console.print(Panel(t, title="[bold]macstrap run[/]", border_style="cyan"))
    console.print()


# ── Click command ──────────────────────────────────────────────────────────

@click.command("run")
@click.argument("host", required=False)
@click.option(
    "--user", "-u",
    default=None,
    help="SSH username (default: current OS user).",
)
@click.option(
    "--tag", "-t",
    multiple=True,
    help="Only run roles matching these tags (repeatable).",
)
@click.option(
    "--check", is_flag=True,
    help="Dry run – show what would change without applying.",
)
@click.option(
    "--dir", "--config", "package_dir",
    multiple=True,
    show_default=True,
    type=click.Path(exists=True, file_okay=False),
    help="Config directory containing packages-*.txt files (repeatable).",
)
@click.option(
    "--xcode-xip",
    type=click.Path(exists=True, dir_okay=False, resolve_path=True),
    help="Xcode .xip file on this Mac, for [xcode]. Asked for when it is needed.",
)
def cmd_run(
    host: str | None,
    user: str | None,
    tag: tuple[str, ...],
    check: bool,
    package_dir: tuple[str, ...],
    xcode_xip: str | None,
) -> None:
    """Run Mac setup on HOST via SSH.

    \b
    HOST can be:
      mac-mini-openclaw.local   (mDNS, default if omitted)
      192.168.1.100             (IPv4)

    If HOST is omitted, uses the default target from the credential store.

    \b
    Examples:
      macstrap run
      macstrap run mac-mini-openclaw.local
      macstrap run 192.168.1.100 --user mac-mini
      macstrap run --config my-openclaw-setup 192.168.1.101
      macstrap run --dir my-mac-mini --dir my-openclaw-setup 192.168.1.101
      macstrap run mac-mini-openclaw.local --tag homebrew
      macstrap run mac-mini-openclaw.local --check
    """
    # ── Ensure remote requirements are met ───────────────────────────────
    from macstrap.compat import require_remote  # noqa: PLC0415
    require_remote()

    store = get_store()

    # Without config files the defaults would still apply, for example replacing
    # ~/.zshrc on the target. Don't do that just because of the current directory.
    if not package_dir and not _has_config(Path(".")):
        raise click.ClickException(
            f"No settings.toml or packages-*.txt in {Path('.').resolve()}.\n"
            "Create a config directory and pass it with --dir:\n\n"
            "  macstrap init --dir my-mac\n"
            "  macstrap run --dir my-mac <host>"
        )

    # ── Resolve host (support user@host syntax) ────────────────────────────
    raw_host = host or store.get_target()
    if not raw_host:
        console.print(
            "[red]✗[/]  No host specified and no default target found.\n"
            "    Run [cyan]macstrap ssh-auth <host>[/] first, or pass HOST explicitly."
        )
        raise SystemExit(1)

    # Parse optional user@host syntax
    user_from_arg: str | None = None
    if raw_host and "@" in raw_host:
        user_from_arg, effective_host = raw_host.split("@", 1)
    else:
        effective_host = raw_host

    # ── Resolve SSH user (priority: --user flag > user@host > stored > local OS user)
    effective_user = user or user_from_arg or store.get_user(effective_host) or getpass.getuser()

    # ── Retrieve or prompt for become (sudo) password ───────────────────
    password = store.get_pass(effective_host)
    password_from_prompt = False
    if not password:
        password = click.prompt(
            f"  sudo password for {effective_user}@{effective_host}",
            hide_input=True,
        )
        password_from_prompt = True

    # ── Locate ansible-playbook ────────────────────────────────────────────
    ansible_pb = shutil.which("ansible-playbook")
    if not ansible_pb:
        console.print(
            "[red]✗[/]  ansible-playbook not found in PATH.\n"
            "    Remote commands require ansible-core:\n\n"
            + REMOTE_INSTALL_HINT
        )
        raise SystemExit(1)

    # ── Read package files and settings ──────────────────────────────────────
    pkg_dirs = [Path(p).resolve() for p in (package_dir or (".",))]
    packages = _merge_packages(pkg_dirs)
    loaded = load_settings(pkg_dirs)
    settings = loaded.roles
    for warning in loaded.warnings:
        console.print(f"[yellow]⚠[/]  {escape(warning)}")
    total_pkgs = sum(len(v) for v in packages.values())
    if total_pkgs == 0:
        console.print(
            "[yellow]⚠[/]  No packages found in config dirs:\n"
            f"    [dim]{', '.join(str(p) for p in pkg_dirs)}[/]\n"
            "    Run [cyan]macstrap init[/] to create template package files.\n"
            "    Continuing – roles that need no packages will still run.\n"
        )

    # ── Print summary ──────────────────────────────────────────────────────
    _print_summary(effective_host, effective_user, pkg_dirs, packages, settings, tag, check)

    chosen = None
    if (loaded.secrets.keychain or loaded.secrets.files) and (not tag or "secrets" in tag):
        chosen = delivery.select(loaded.secrets, store)
        console.print(f"[dim]  vault: {escape(str(chosen.vault_path))}[/]\n", soft_wrap=True)
    elif "secrets" in tag:
        console.print("[yellow]⚠[/]  No \\[secrets] declared in the config dirs.\n")

    tunnel_token = None
    if settings["cloudflared"] and not check and (not tag or {"cloudflared", "tunnel"} & set(tag)):
        tunnel_token = _get_tunnel_token(effective_host, effective_user)

    if xcode_xip and not loaded.xcode.version:
        raise click.ClickException("--xcode-xip needs [xcode] version in settings.toml")
    if loaded.xcode.version and (not tag or "xcode" in tag):
        loaded.xcode.source = _get_xcode_source(
            loaded.xcode, xcode_xip, effective_host, effective_user, ask=not check
        )

    # ── Ensure community.general collection ───────────────────────────────
    _ensure_collection()

    # ── Build temp workspace and run ansible-playbook ─────────────────────
    with tempfile.TemporaryDirectory(prefix="macstrap-") as tmp_str:
        tmp = Path(tmp_str)

        pass_file = _build_workspace(
            tmp, effective_host, effective_user, packages, settings, password,
            server=loaded.server, volumes=loaded.volumes,
            tunnel_hostname=loaded.tunnel_hostname, tunnel_token=tunnel_token,
            automount=loaded.automount, macos=loaded.macos, git=loaded.git,
            mobile_settings=loaded.mobile, xcode_settings=loaded.xcode,
        )

        cmd: list[str] = [
            ansible_pb,
            "playbook.yml",
            "-i", "inventory/hosts.ini",
            # Do NOT pass --become globally: tasks that need sudo already have
            # become: true individually. A global --become would run everything
            # as root, which breaks tools like Homebrew that refuse to run as root.
            "--become-password-file", str(pass_file),
        ]
        if check:
            cmd.append("--check")
        if tag:
            cmd.extend(["--tags", ",".join(tag)])

        result = subprocess.run(cmd, cwd=str(tmp), env=_ansible_env())

    # ── Secrets: straight over SSH, never through files of the workspace ──
    exit_code = result.returncode
    if chosen and exit_code == 0:
        console.print()
        failed = delivery.deliver(
            console, effective_host, effective_user, chosen, password, check, preview=check
        )
        exit_code = int(failed)
    elif chosen:
        console.print("[yellow]⚠[/]  Secrets were not sent because the setup above failed.")

    # ── Offer to save password after successful run ───────────────────────
    if result.returncode == 0 and password_from_prompt:
        if click.confirm(
            f"\n  Save sudo password for {effective_host}?",
            default=True,
        ):
            store.register(effective_host, password, user=effective_user)
            console.print(f"  [green]\u2713[/]  Credentials saved for {effective_host}.\n")

    sys.exit(exit_code)
