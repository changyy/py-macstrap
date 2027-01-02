# From unboxing to a working Mac mini

English | [繁體中文](mac-mini-setup.zh-TW.md)

Set up a Mac mini that runs around the clock and that you manage over SSH from another Mac, the *controller*. You need a display and keyboard for steps 1 and 2 only.

The examples use `mini-01` as the hostname and `<account>` for the administrator account on the Mac mini. This guide needs macstrap 1.7.0 or later.

## Before you start

| Decide | Options |
|---|---|
| **Apple Account** | If programs or AI agents will run unattended, consider not signing in to iCloud, so they cannot reach your files, photos and messages. Without "Find My" there is no Activation Lock if the Mac is stolen. Keep the invoice and serial number either way |
| **FileVault** | On: better protection if the Mac is stolen, but after every restart someone has to unlock the disk before services start. Off: the Mac recovers from a power failure by itself, but whoever has it may be able to read the data |
| **External disk** | Optional. Good for projects and build output. Formatting erases it, so copy anything you need first |

## 1. Finish the macOS setup

**Where: Mac mini, with display and keyboard**

- [ ] Create an **administrator** account with a password. macstrap needs it for `sudo`
- [ ] Connect Ethernet if you can; it is more reliable than Wi-Fi for a Mac that is always on
- [ ] Install macOS updates now, then turn off automatic installation so the Mac does not restart during work. Remember to update it by hand

You do not need to install Xcode, Python or Homebrew.

## 2. Turn on remote access

**Where: Mac mini, then a check from the controller**

Open Terminal **on the Mac mini** and run:

```bash
curl -fsSL https://raw.githubusercontent.com/changyy/py-macstrap/main/bootstrap.sh | bash -s -- --vnc mini-01
```

It sets the hostname, turns off sleep, turns on Remote Login (SSH) and helps you turn on Screen Sharing. It installs nothing, and you can [read it first](../bootstrap.sh). Leave out `--vnc` if you never need the desktop.

Turn Screen Sharing on **by hand** in the window the script opens. If it is switched on by a command instead, the port is open but logins fail with "Screen Sharing is not permitted".

If you use an external disk, go to macOS **System Settings → General → Sharing → Remote Login → ⓘ** and turn on **Allow full disk access for remote users**. Otherwise macOS may refuse access to the disk over SSH.

Check from the controller:

```bash
ssh <account>@mini-01.local hostname
open vnc://mini-01.local
```

Log in to Screen Sharing with the macOS account. If both work, you can remove the display and keyboard.

## 3. Prepare the external disk (optional)

**Where: Mac mini**

Skip this step without an external disk. Otherwise format it as **APFS** in Disk Utility. **This erases the disk.** Choose plain APFS unless a project needs a case-sensitive file system.

Then run this on the Mac mini, in Terminal or over `ssh -t`:

```bash
diskutil info /Volumes/<disk> | grep -E 'Volume UUID|Owners|File System Personality'
sudo diskutil enableOwnership /Volumes/<disk>
sudo chown <account>:staff /Volumes/<disk>
```

- **Ownership** must be on, or file permissions have no effect on the disk.
- **`chown`** lets your account write to the top level of the disk. It does not change the files inside.
- **Write down the UUID.** You need it in the next step. It changes if you format the disk again.

## 4. Describe the setup

**Where: controller**

On the **controller**, install macstrap and create the config files:

```bash
pipx install --include-deps 'macstrap[remote]'
macstrap init --dir my-mac
```

Edit `my-mac/settings.toml`. The file already has a `[roles]` section, so change the values there instead of adding a second one. This example is for a Mac that is always on, with one external disk:

```toml
[roles]
homebrew = true
server = true        # no sleep, restart after a power failure

[server]
automount = true     # mount external disks before anyone logs in

# Remove this section if you have no external disk.
[volumes.work]
uuid = "XXXXXXXX-XXXX-XXXX-XXXX-XXXXXXXXXXXX"
case_sensitive = false
owners = true
```

With `automount` off, macOS mounts external disks only after someone logs in to the desktop, so services that need the disk fail after a restart.

List the software in the `packages-*.txt` files, one package per line. Look at two things before you continue:

- **`packages-appstore.txt`** lists Xcode by default. Remove the line, or sign in to the App Store on the Mac mini first.
- **The `shell` role** is on by default and replaces `~/.zshrc`. A backup is kept in the same folder. Set `shell = false` if you manage that file yourself.

Never write passwords or tokens in these files. Use [`macstrap vault`](../README.md#secrets).

## 5. Apply it

**Where: controller**

```bash
macstrap ssh-auth mini-01.local --user <account>          # copy the SSH key, store the sudo password
macstrap run --tag server --dir my-mac mini-01.local      # installs the Command Line Tools and power settings
macstrap run --check --dir my-mac mini-01.local           # preview the rest
macstrap run --dir my-mac mini-01.local                   # apply
macstrap verify --dir my-mac mini-01.local                # check
```

- The second command already changes the Mac. It runs first because a full preview needs Python, which comes with the Command Line Tools. That installation shows no output for a while.
- In the preview, look for `failed=0`. Many `skipping` lines are normal.
- If a declared disk is missing or is the wrong one, `run` stops before it installs anything.

You can run `macstrap run` again at any time. It skips what is already in place.

## 6. Test a restart

**Where: controller**

Do this before you rely on the Mac. Save your work on it, then run:

```bash
ssh -t <account>@mini-01.local 'sudo shutdown -r now'
```

With FileVault on, unlock the disk first. Otherwise **do not log in to the desktop**, wait a few minutes and check from the controller:

```bash
ssh <account>@mini-01.local 'uptime; ls /Volumes'         # the external disk is listed
macstrap verify --dir my-mac mini-01.local                # everything passes
open vnc://mini-01.local                                  # the login window appears
```

`ls /Volumes` alone can mislead, because a leftover folder may have the same name as the disk. `verify` compares the UUID.

- [ ] Optional: while the Mac is idle, cut the power and restore it. The Mac should start by itself

## Troubleshooting

| Problem | What to do |
|---|---|
| `mini-01.local` is not found | Check that both Macs are on the same network, or use the IP address. Register it with `ssh-auth` too |
| SSH refuses to connect after you erased the Mac | The host key changed. If you erased it yourself, run `ssh-keygen -R mini-01.local` |
| SSH works, but Screen Sharing stays at "Connecting…" | Run `ssh -N -L 5901:localhost:5900 <account>@mini-01.local`, keep it open, and open `vnc://localhost:5901`. If that works, the problem is the network between the two Macs |
| "Screen Sharing is not permitted" | Turn Screen Sharing off and on again by hand on the Mac mini |
| The volume check fails | Read the message: the disk is not connected, the UUID is different, or ownership is off |
| The external disk is missing after a restart | Check `automount = true`, run `macstrap run --tag server`, and restart once more |
| The sudo password changed | `macstrap ssh-auth mini-01.local --user <account> --skip-key-copy --update` |

## Next steps

- [Reach your Mac mini from anywhere with Cloudflare](cloudflare-remote-access.md)
- [All settings and commands](../README.md)
