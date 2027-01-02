# macstrap

[![PyPI](https://img.shields.io/pypi/v/macstrap.svg)](https://pypi.org/project/macstrap/)
[![PyPI Downloads](https://static.pepy.tech/badge/macstrap)](https://pepy.tech/projects/macstrap)

A CLI tool for setting up and managing Macs — no Ansible knowledge required.

Define what you want installed in plain text files, then run a single command to apply the full setup. Works both **locally** (on the Mac itself) and **remotely** (over SSH from another machine). Safe to re-run anytime; already-installed items are skipped.

---

## Guides

| Guide | Languages |
|---|---|
| From unboxing to a working Mac mini | [English](https://github.com/changyy/py-macstrap/blob/main/docs/mac-mini-setup.md) · [繁體中文](https://github.com/changyy/py-macstrap/blob/main/docs/mac-mini-setup.zh-TW.md) |
| Reach your Mac mini from anywhere with Cloudflare | [English](https://github.com/changyy/py-macstrap/blob/main/docs/cloudflare-remote-access.md) · [繁體中文](https://github.com/changyy/py-macstrap/blob/main/docs/cloudflare-remote-access.zh-TW.md) |

---

## Quick Start: Fresh Mac mini

You need the new Mac and a second computer (the *controller*) that sets it up over SSH. The new Mac does **not** need Xcode, Python, Homebrew or macstrap beforehand: the first run installs the Command Line Tools, and the enabled roles install the rest.

### Step 1: Prepare the new Mac

Do this once, with a display and keyboard attached:

1. Finish the macOS setup assistant and create an **administrator** account with a password (macstrap needs `sudo`).
2. Connect it to the network. Ethernet is recommended for an always-on Mac.
3. Open Terminal and run this. It asks for a hostname (for example `mac-mini-01`), turns off sleep while plugged in, turns on **Remote Login** (SSH) and prints the account and address to connect to. It installs nothing, and you can [read it first](https://github.com/changyy/py-macstrap/blob/main/bootstrap.sh):

```bash
curl -fsSL https://raw.githubusercontent.com/changyy/py-macstrap/main/bootstrap.sh | bash
```

To skip the question, pass the hostname yourself. Add `--vnc` to set up **Screen Sharing** too, for apps that need the desktop. macOS only accepts this switch by hand, so the script opens the settings on the new Mac and waits:

```bash
curl -fsSL https://raw.githubusercontent.com/changyy/py-macstrap/main/bootstrap.sh | bash -s -- --vnc mac-mini-01
```

For Screen Sharing, log in with your macOS account; no separate VNC password is set, because those are limited to 8 characters. **Remote Management** is not needed; if it is on, it provides Screen Sharing instead. `macstrap run` and `macstrap verify` report whether macOS really allows screen logins, which an open port alone does not show.

If macOS does not let Terminal turn on one of these services, the script opens **System Settings → General → Sharing** and waits for you to switch it on. You can also do all of this by hand there: set the local hostname, turn on **Remote Login** and make sure your account is allowed to connect.

The script can be run again at any time. Repeat it from the controller to get the result there, ready to copy:

```bash
ssh <account>@mac-mini-01.local 'curl -fsSL https://raw.githubusercontent.com/changyy/py-macstrap/main/bootstrap.sh | bash'
```

Once everything is set, it changes nothing and only asks for the SSH login password. To change the hostname over SSH, use `ssh -t` and add `-s -- <hostname>` after `bash`.

Some setups need a little more:

| If you… | Also do this on the new Mac |
|---|---|
| Install App Store apps | Sign in to the App Store. `macstrap init` lists Xcode in `packages-appstore.txt` by default; remove that line if you don't need it |
| Declare `[volumes]` | Connect and format the disk first, then copy its UUID into `settings.toml` |
| Access external disks over SSH | If access is denied, turn on **Allow full disk access for remote users** in the Remote Login options |
| Use Docker Desktop | After the first run, open it once on the desktop to accept the licence |
| Use FileVault | Expect to unlock the disk after every restart, including after a power failure |

### Step 2: Install macstrap on the controller

Requires Python 3.10+. With [pipx](https://pipx.pypa.io):

```bash
pipx install --include-deps 'macstrap[remote]'
```

`--include-deps` is required: it also puts `ansible-playbook` and `ansible-galaxy` on your PATH. Or use a virtual environment:

```bash
python3 -m venv ~/.macstrap/venv
~/.macstrap/venv/bin/pip install 'macstrap[remote]'
export PATH="$HOME/.macstrap/venv/bin:$PATH"   # add this line to your shell profile
```

### Step 3: Set up the new Mac from the controller

```bash
macstrap init --dir my-mac                                     # create package + settings files, then edit them
macstrap ssh-auth mac-mini-01.local --user <account>           # copy your SSH key, store the sudo password
macstrap run --check --dir my-mac mac-mini-01.local            # preview
macstrap run --dir my-mac mac-mini-01.local                    # apply
macstrap verify --dir my-mac mac-mini-01.local                 # check the result
```

On a Mac without Command Line Tools the preview ends after the bootstrap phase, because Python is not available yet. To preview the roles as well, install the tools first with `xcode-select --install` on the new Mac.

For an always-on Mac, set `server = true` in `settings.toml` (see [Always-on power settings](#always-on-power-settings)).

### Alternative: run macstrap on the new Mac itself

Without a second computer you can still use the [local commands](#local-commands). They need Python, which comes with the Command Line Tools:

```bash
xcode-select --install      # click "Install" in the dialog and wait
curl -fsSL https://raw.githubusercontent.com/changyy/py-macstrap/main/install.sh | bash
source ~/.zshenv            # or open a new terminal

macstrap local install-brew
macstrap local enable-ssh
macstrap local setup-server-mode
```

If you installed the full Xcode instead, accept its license first (`sudo xcodebuild -license accept`), or `python3` will not run. The `python` command does not exist on macOS; use `python3`.

This installs macstrap in `~/.macstrap/venv` without the remote commands. To manage other Macs from this one, follow Step 2.

### Development install

```bash
git clone https://github.com/changyy/py-macstrap.git
cd py-macstrap
python3 -m venv .venv && source .venv/bin/activate
pip install --upgrade pip && pip install -e '.[remote,dev]'
```

---

## Local Commands

Run these **on the Mac itself** for initial machine setup:

### `macstrap local enable-ssh`

Enable the macOS SSH server (Remote Login) so other machines can connect:

```
% macstrap local enable-ssh
✓  Remote Login (SSH) enabled.

  This Mac is reachable at:  mac-mini.local
  SSH user:                  user

  Test from another machine:
    ssh user@mac-mini.local
```

### `macstrap local install-xcode-tools`

Install Xcode Command Line Tools (git, compilers, Python, etc.):

```
% macstrap local install-xcode-tools
✓  Xcode Command Line Tools already installed (v16.2.0.0.1.1733547573).
```

If not yet installed, macstrap uses `softwareupdate` to install non-interactively. This is not the full Xcode; see [Xcode](#xcode) for that. The old name `install-xcode` still works.

### `macstrap local install-brew`

Install Homebrew package manager:

```
% macstrap local install-brew
✓  Homebrew 5.0.13 is already installed.
```

Automatically adds `brew shellenv` to `~/.zprofile` and `~/.zshrc`.

### `macstrap local install-macports`

Install MacPorts package manager (auto-detects macOS version):

```
% macstrap local install-macports
✓  MacPorts is already installed (Version: 2.11.6).
```

Downloads the correct `.pkg` from GitHub releases for your macOS version.

### `macstrap local upgrade-python`

Ensure Python meets the minimum version for remote commands (currently 3.10+):

```
% macstrap local upgrade-python
  Current Python: 3.9.6
  Required:       3.10+ (for remote commands)

  Installing python3 via Homebrew...
✓  Python 3.x.x installed via Homebrew.

Next steps:

  1. Reinstall macstrap with remote support, using the new Python:
       /opt/homebrew/bin/python3 -m venv --clear ~/.macstrap/venv
       ~/.macstrap/venv/bin/pip install 'macstrap[remote]'

  2. Open a new terminal. If macstrap is not found, add ~/.macstrap/venv/bin to your PATH.
```

If Python already meets the requirement:

```
% macstrap local upgrade-python
✓  Python 3.12.8 already meets the minimum (3.10+).
```

### `macstrap local setup-server-mode`

Configure macOS for always-on server use (ideal for a headless Mac mini):

```
% macstrap local setup-server-mode

Configuring server mode...
  You may be prompted for your sudo password.

  ✓  永不休眠 (system sleep disabled)
  ✓  螢幕永不關閉 (display sleep disabled)
  ✓  硬碟永不休眠 (disk sleep disabled)
  ✓  斷電後自動重新開機 (auto restart on power loss)
  ✓  網路喚醒 (Wake-on-LAN enabled)

  ✓  5 setting(s) applied, 0 already correct.
```

Safe to re-run — already-correct settings are skipped.

---

## Remote Commands

Run these **from another machine** to manage Macs over SSH.

### 1. Initialise config files

```
% macstrap init
% macstrap init --examples
```

This creates a `settings.toml` and package list files:

```
settings.toml               # enable/disable roles (see below)
packages-macports.txt       # MacPorts packages
packages-brew.txt           # Homebrew formulae
packages-brew-casks.txt     # Homebrew casks (GUI apps)
packages-npm-global.txt     # Global npm packages (installed via nvm)
packages-pip-global.txt     # Global pip packages
```

Edit the package files like a shopping list — one package per line, `#` for comments:

```
# packages-brew.txt
git
gh
fzf
ripgrep
```

Use `--examples` to also create starter config directories under `examples/` (such as `ai-cli`, `openclaw`, `utilities-dev`, `php8.3-dev`).

---

### 2. Configure roles via `settings.toml`

Control which setup roles are enabled:

```toml
# settings.toml
[roles]
macports = false
homebrew = true
nvm = false
openjdk = false
docker = false
shell = true
pip = true
```

| Role | Default | What it does |
|------|:-------:|-------------|
| `macports` | off | Installs MacPorts and packages from `packages-macports.txt` |
| `homebrew` | **on** | Installs Homebrew formulae from `packages-brew.txt` and casks from `packages-brew-casks.txt` |
| `nvm` | off | Installs nvm, Node.js (v22), and global npm packages from `packages-npm-global.txt` |
| `openjdk` | off | Configures Java symlink/PATH for Homebrew OpenJDK |
| `docker` | off | Checks Docker Desktop status (install via `packages-brew-casks.txt`) |
| `shell` | **on** | Deploys unified `~/.zshrc` with PATH entries for enabled tools |
| `pip` | **on** | Installs global pip packages from `packages-pip-global.txt` |
| `server` | off | Applies always-on power settings (`pmset`) from `[server]` |
| `cloudflared` | off | Sets up private remote access through a Cloudflare Tunnel, see `[cloudflared]` |

Only enabled roles run during `macstrap run`. If `settings.toml` is missing, defaults apply. Unknown keys are reported and ignored; values of the wrong type stop the run.

#### Always-on power settings

The `server` role applies the same settings as `macstrap local setup-server-mode`, but over SSH. Override single values in `[server]`; anything you leave out keeps the default shown here:

```toml
[roles]
server = true

[server]
sleep = 0
displaysleep = 0
disksleep = 0
autorestart = 1
womp = 1
```

Set `automount = true` in `[server]` when services need an external disk after a restart. By default macOS mounts external disks only after someone logs in to the desktop. The setting takes effect after the next restart; `false` leaves the Mac's current setting alone.

`macstrap run --check --tag server` previews the changes and `macstrap verify` compares the current values.

#### macOS preferences

Optional settings for the SSH user. Anything you leave out is not changed:

```toml
[macos]
clock_24h = true      # 24-hour time throughout macOS
clock_seconds = true  # show seconds in the menu bar clock
```

They run with every `macstrap run`, or alone with `--tag macos`. The menu bar is refreshed only when something changed; apps that are already open may need a restart to show 24-hour time.

#### Git

Optional Git settings for the SSH user. Anything you leave out is not changed:

```toml
[git]
user_name = "Your Name"
user_email = "you@example.com"
protect_branches = ["main", "master"]
github_token = "example-token"        # a name from [secrets] keychain
```

They run with every `macstrap run`, or alone with `--tag git`, and `verify` reports what differs.

**`protect_branches`** installs one pre-push hook for all repositories of that user. It refuses a push that would overwrite or delete these branches; normal pushes, other branches and the hooks of each repository work as before. This guards against mistakes only: `git push --no-verify` and the GitHub API bypass it. It needs Git 2.54 or newer; if the Mac has an older one, add `git` to `packages-brew.txt`.

**`github_token`** lets Git read the token from the macstrap keychain whenever it connects to github.com, and replaces other credential helpers for github.com. `git@github.com:` addresses are switched to HTTPS, so no SSH key is needed. Use a fine-grained token that covers only the repositories this Mac needs. In an SSH session Git asks once for the login password of the Mac to unlock the keychain; without a terminal it stops with a message instead.

#### Flutter and Android SDK

Optional. Installs exactly the declared versions, without Android Studio:

```toml
[flutter]
version = "3.47.6"                # a stable release
path = "~/flutter"

[android]
sdk = "~/Library/Android/sdk"
accept_licenses = true            # you have read https://developer.android.com/studio/terms
packages = ["platform-tools", "platforms;android-36", "build-tools;36.0.0"]
# java_home = "..."               # default: openjdk@17 from Homebrew
```

Add `openjdk@17` to `packages-brew.txt`. To run only this part, use `--tag homebrew --tag mobile`; the downloads are several GB. `verify` compares the versions.

- Downloads come from Google and are checked against its published checksums.
- `PATH`, `JAVA_HOME` and `ANDROID_HOME` are set in a marked block in `~/.zshenv`; the rest of the file is kept. Flutter is also configured to use this SDK and JDK. The JDK is linked in `~/Library/Java/JavaVirtualMachines`, so `/usr/libexec/java_home` finds it.
- Changing `version` replaces the Flutter folder on the next run. A folder that macstrap did not install is never replaced.
- Android packages you no longer declare stay installed.

#### Xcode

Optional. Installs the full Xcode from the `.xip` file that Apple offers to developers. Download it once from https://developer.apple.com/download/all/ on the Mac you run macstrap on (a free Apple Account is enough). The target needs no Apple Account:

```toml
[xcode]
version = "27.3"
platforms = ["iOS"]                     # also tvOS, watchOS, visionOS
accept_license = true                   # you have read https://www.apple.com/legal/sla/docs/xcode.pdf
```

`run` asks where the file is when the target needs it. Or name it yourself:

```
% macstrap run --dir my-mac --tag xcode --xcode-xip ~/Downloads/Xcode_27.3.xip mac-mini.local
```

macstrap sends the file to the target, expands it there, accepts the license, installs the additional components, lets the target download the platforms from Apple, and selects this Xcode. To run only this part, use `--tag xcode`. The target needs 30 GB of free space; each platform is a download of several GB.

- Only files signed by Apple are accepted. Nothing is replaced until the new Xcode is expanded and verified.
- `source = "/path/to/Xcode.xip"` in `[xcode]` sets a fixed place instead. The file is only needed for installing. You can delete it when all Macs have this version.
- To update, download the new file, change `version` and run again. An Xcode that macstrap did not install is never replaced.
- To install the newest version from the App Store instead, sign in there on the target and list Xcode in `packages-appstore.txt`.

#### Secrets

`macstrap vault` keeps passwords, tokens and key files in one encrypted file, and `macstrap run` sends each Mac only the ones it needs.

```
% macstrap vault init                               # creates .vault and its key
% macstrap vault backup-key                         # save the key in a password manager
% macstrap vault set example-token                  # asks for the value
% macstrap vault add-file example-key ~/Desktop/example_key
```

Declare the names, never the values, in `settings.toml`:

```toml
[secrets]
keychain = ["example-token", "example-app-*"]   # * matches several names

[secrets.files]
example-key = "~/.ssh/example_key"
```

```
% macstrap vault check profiles                     # compare the vault with all settings.toml below profiles/
% macstrap run --tag secrets --dir my-mac <host>    # or a full run
```

**Which vault:** `--vault`, then `$MACSTRAP_VAULT`, then `vault = "..."` in `[secrets]` (relative to that file, for `run` and `verify`), then `.vault` in the current directory. Only `init` creates one.

**The vault file** uses the Ansible Vault format; names are encrypted too. Its random key stays in the credential store of this machine. Without a backup of the key the file cannot be opened on another machine. Commit the file only to a private repository: Git keeps old versions, so if the key ever leaks, change every secret in it.

**Checks:** `vault check` lists where each item is used, items that nothing uses, and declared names that are not in the vault. It never prints values. `run` stops before touching the Mac if a declared name is missing, and `verify` reports missing or different values.

**On the target**, text values go into a separate keychain, `macstrap.keychain-db`, which does not lock with the screen. Account and service are both the item name:

```
% security find-generic-password -a example-token -s example-token -w
```

On the desktop it is unlocked at login. An SSH session has to unlock it once, with the login password:

```
% ~/.local/bin/macstrap-unlock
```

Files are written with mode 600. macstrap does not replace a file it did not write itself. Items you no longer declare stay on the target until you remove them there.

This protects against searching files, accidental commits and copied backups. While the keychain is unlocked, any program running as that user can read it. It also requires that the sudo password is the login keychain's password, which is the macOS default.

**Existing keychain items:** copy generic passwords from this Mac's login keychain if their account and service are the same name:

```
% macstrap vault import --prefix app-one- --prefix app-two- --suffix -password --dry-run
% macstrap vault import --prefix app-one- --prefix app-two- --suffix -password
```

A name must start with any `--prefix` and, if you give `--suffix`, end with any of them. If the vault already has a different value, you choose for each item: skip, replace, or store it under a new name. Values are never shown, and nothing is saved until the end. In scripts use `--on-conflict skip` or `--on-conflict replace` with `--yes`; without a terminal the default is skip.

#### Private remote access (Cloudflare Tunnel)

The `cloudflared` role lets you reach a Mac from outside your network without opening ports on the router:

```toml
[roles]
cloudflared = true

[cloudflared]
hostname = "mini-01.home.example.com"
```

It installs `cloudflared` and `dnsmasq` with Homebrew and runs both as system services, so they start without anyone logging in. `cloudflared` ignores `/etc/hosts`; the private DNS listens on `127.0.0.1` only and answers with the current Ethernet or Wi-Fi address, so the Mac does not need a fixed IP.

**Set up in the Cloudflare dashboard by hand:** the tunnel, a private hostname route for the same name, and the rules for who may connect. By default every device enrolled in your organization can reach the routes behind a tunnel, so add those rules before you enroll devices.

**Token:** the first run asks for the tunnel token without showing it; you can paste the whole install command. It is stored only on the target, readable by root, and never in your config files. Set `MACSTRAP_CLOUDFLARED_TOKEN` for unattended runs or to replace the token after rotating it.

**Hostname:** use a subdomain of a domain you own; no public DNS record is needed. Avoid `.internal`, which Cloudflare's device client sends to the local DNS by default, and `.local`, which is not accepted.

The run stops without changes if `dnsmasq` already has other configuration or `cloudflared` was set up without a token file. Run it from the local network: changing the service interrupts the tunnel. `macstrap verify` checks the connection, the private DNS and the token's file permissions.

#### Volume guard

Declare the external volumes a Mac depends on. `macstrap run` checks them before anything is installed, also with `--check` or `--tag`, and stops if one is missing or different. `macstrap verify` reports the same checks.

```toml
[volumes.work]
uuid = "XXXXXXXX-XXXX-XXXX-XXXX-XXXXXXXXXXXX"  # diskutil info /Volumes/<name> | grep 'Volume UUID'
case_sensitive = false          # optional
owners = true                   # optional: file ownership is enforced
mount_point = "/Volumes/Work"   # optional
```

Volumes are identified by UUID, so a leftover folder in `/Volumes` or another disk with the same name does not pass. The guard only checks and never changes a disk. If ownership is off, turn it on with `sudo diskutil enableOwnership /Volumes/<name>`. Reformatting a volume changes its UUID.

##### Name and folders

Optional; most setups do not need this. If your own workflow relies on fixed paths, macstrap can name a declared volume and create and check its folders. There is no built-in layout: list your own, and keep it in a private config directory if you do not want to share it.

```toml
[volumes.work]
uuid = "XXXXXXXX-XXXX-XXXX-XXXX-XXXXXXXXXXXX"
name = "Work"                         # mounted at /Volumes/Work; use instead of mount_point
directories = ["folder-a", "folder-b/sub"]  # owned by the SSH user
no_backup = ["folder-a"]                    # of these, skip in Time Machine
```

This runs with every `macstrap run`, or alone with `--tag volumes`. Use `--check` to preview it.

| Situation | Result |
|---|---|
| Name and folders are already right | Reported, nothing is changed |
| Name differs or a folder is missing | Volume renamed, folder created |
| A `no_backup` folder is still backed up | Folder excluded from Time Machine |
| Disk is not connected | Run stops, nothing is created on the internal disk |
| Name is used by something else in `/Volumes` | Run stops, nothing is renamed |

Existing folders and their permissions are left alone, and folders you remove from the list are not deleted. Folders in `no_backup` are marked with `tmutil addexclusion`; the mark moves with the folder and stays when you remove it from the list (undo with `tmutil removeexclusion <folder>`). macstrap never formats, partitions or erases a disk. Renaming changes the path, so first stop programs that use the old one.

#### Layering config directories

`--dir` can be repeated. Package lists are combined, and for `settings.toml` later directories override only the keys they set. This keeps shared settings in one place and per-machine differences in another:

```
% macstrap run --dir profiles/mac-mini --dir profiles/hosts/mini-01 mini-01.local
```

---

### 3. Register a host

`ssh-auth` does two things:

1. **Copy your SSH public key** to the remote Mac (one-time, requires SSH password)
2. **Store the sudo password** in the system credential store

```
% macstrap ssh-auth mac-mini.local
% macstrap ssh-auth mac-mini.local --user remoteuser
% macstrap ssh-auth 192.168.1.100 --user remoteuser
```

`macstrap run` trusts a host the first time it connects and refuses to connect if its SSH host key changes later. After erasing or replacing a Mac, remove the old key first:

```
% ssh-keygen -R mac-mini.local
```

If SSH key auth is already set up, skip the key copy:

```
% macstrap ssh-auth mac-mini.local --skip-key-copy
```

You can register multiple machines — each gets its own credential entry.

---

### 4. Run setup

```
% macstrap run
% macstrap run mac-mini.local
% macstrap run 192.168.1.100
% macstrap run remoteuser@mac-mini.local
% macstrap run --config examples/ai-cli --config examples/openclaw 192.168.1.100
```

Without `--dir`, the config files are read from the current directory; if there are none, the run stops before connecting. macstrap connects over SSH, reads your `settings.toml` and package files, and installs everything that isn't already there. First run takes 30-60 minutes (MacPorts compiles from source). Subsequent runs take about 1 minute.

**SSH user resolution order** (highest priority first):

1. `--user` flag
2. `user@host` inline syntax
3. SSH user stored at `ssh-auth` time
4. Local OS username (fallback)

---

### 5. Verify installation

Check whether every package in your files is installed on the remote Mac:

```
% macstrap verify
% macstrap verify mac-mini.local
% macstrap verify 192.168.1.100 --user remoteuser
% macstrap verify --dir profiles/mac-mini --dir profiles/hosts/mini-01 mini-01.local
```

Pass the same `--dir` options as for `macstrap run`. App Store apps and install scripts are checked too; packages whose role is off are skipped.

Output example:

```
  Tools
  ✓  brew       Homebrew 4.4.12
  ✓  port       Version: 2.12.3
  ✓  nvm        0.40.1
  ✓  node       v22.14.0
  ✗  docker     not found
  ✓  java       openjdk version "21.0.7" 2025-04-15
  ✓  python3    Python 3.13.2

  Homebrew (2/3)
  ✓  git
  ✓  ripgrep
  ✗  htop  (missing)

  ⚠  2 installed, 1 missing
```

Exits with code `0` if everything is present, `1` if anything is missing — useful in CI or scripts.

---

### Run only part of the setup

Use `--tag` to apply a single role:

```
% macstrap run --tag homebrew
% macstrap run mac-mini.local --tag macports
% macstrap run --tag nvm
% macstrap run --tag shell
% macstrap run --tag pip
```

Available tags: `volumes` `server` `macos` `macports` `homebrew` `cloudflared` `nvm` `npm` `docker` `openjdk` `shell` `pip`

> **Note:** `--tag` selects which roles to consider, but `settings.toml` is the master switch. A role disabled in settings will be skipped even if selected by `--tag`.

### Dry run

Preview what would change without applying:

```
% macstrap run --check
% macstrap run mac-mini.local --check
```

Read-only probes still run on the target so the preview is accurate; this includes the `check` commands in `packages-scripts.txt`. On a Mac without Homebrew, packages are listed instead of resolved. On a Mac without Xcode CLT, the preview stops after the bootstrap phase because Python is not available yet.

---

### Manage registered hosts

```
% macstrap list

  macstrap credential store  (macOS Keychain)
  Default target: mac-mini.local

  Host              User          Password
  mac-mini.local    remoteuser    ✓ stored   ← default
  192.168.1.200     admin         ✓ stored
```

```
% macstrap delete mac-mini.local
% macstrap delete-all
```

---

## Example: install OpenJDK + Docker Desktop

```bash
macstrap init

# Enable the roles in settings.toml
# [roles]
# homebrew = true
# openjdk = true
# docker = true

echo "openjdk" >> packages-brew.txt
echo "docker" >> packages-brew-casks.txt
macstrap ssh-auth mac-mini.local
macstrap run mac-mini.local
macstrap verify mac-mini.local
```

After Docker Desktop is installed, sign in to the target Mac desktop and launch Docker once to accept the licence and complete first-run setup.

---

## What gets installed

macstrap first bootstraps the target Mac over raw SSH (installing Xcode CLT if missing), then runs enabled Ansible roles:

| Phase | Role | What it does |
|-------|------|-------------|
| Bootstrap | *(raw SSH)* | Installs Xcode Command Line Tools via `softwareupdate` if missing |
| Main | `macports` | Installs MacPorts and packages from `packages-macports.txt` |
| Main | `homebrew` | Installs Homebrew formulae and casks |
| Main | `cloudflared` | Sets up a Cloudflare Tunnel and private DNS |
| Main | `nvm` | Installs nvm, Node.js, and global npm packages |
| Main | `docker` | Checks Docker Desktop status |
| Main | `openjdk` | Configures Java symlink/PATH for Homebrew OpenJDK |
| Main | `shell` | Deploys unified `~/.zshrc` with PATH entries for all tools |
| Main | `pip_global` | Installs global pip packages |

All roles are idempotent — re-running only installs what is missing. Each role is controlled by `settings.toml` and only runs when enabled.

### Fresh Mac note

On a brand-new Mac, macOS intercepts `/usr/bin/python3` and shows an installation dialog instead of running Python. macstrap handles this automatically over SSH: the bootstrap phase uses raw SSH commands (no Python needed) to install Xcode CLT first, then hands off to the normal Ansible playbook.

---

## Credential storage

| Platform | Storage location |
|----------|-----------------|
| macOS | Keychain (`security` command) — visible in Keychain Access |
| Linux | `~/.config/macstrap/` directory (chmod 600) |

Key naming convention:

```
macstrap-target          → current default host
macstrap-hosts           → comma-separated index of all registered hosts
macstrap-pass-{host}     → sudo password for a specific host
macstrap-user-{host}     → SSH username for a specific host
macstrap-vault-key-{id}  → key of an encrypted vault
```

---

## Requirements

- **Local commands:** Python 3.9+ (included with Xcode / Xcode CLT)
- **Remote commands:** Python 3.10+ and ansible-core, installed by `macstrap[remote]` (see [Step 2](#step-2-install-macstrap-on-the-controller))
- SSH access to the target Mac (key-based auth is set up automatically by `ssh-auth`)
- macOS 13+ on the target machine

---

## License

MIT © [changyy](https://github.com/changyy)
