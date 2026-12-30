#!/bin/bash
# Prepare a fresh Mac so macstrap can manage it from another computer.
# Sets the hostname, turns off sleep while plugged in, turns on Remote Login (SSH)
# and, with --vnc, Screen Sharing. Installs nothing.
#
# Usage, in Terminal on the new Mac:
#   curl -fsSL https://raw.githubusercontent.com/changyy/py-macstrap/main/bootstrap.sh | bash -s -- mac-mini-01
#
# Options after "bash -s --":  [--vnc] [HOSTNAME]
# Without HOSTNAME it asks for one, except over SSH.
#
# Safe to run again. Once everything is set it changes nothing and needs no
# password, so it can be repeated over SSH to read the result from there.
set -u

URL="https://raw.githubusercontent.com/changyy/py-macstrap/main/bootstrap.sh"

fail() {
    echo "  ✗  $1" >&2
    exit 1
}

# Only called when something has to change; sudo cannot ask for a password over
# a plain `ssh host command`.
need_sudo() {
    sudo -n true 2>/dev/null && return
    echo "  macOS asks for the password of '$(id -un)' to change settings."
    sudo -v || fail "Administrator access is required. Over SSH, connect with 'ssh -t'."
}

port_open() {
    nc -z -w 2 localhost "$1" >/dev/null 2>&1
}

valid_hostname() {
    [[ "$1" =~ ^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$ ]]
}

# Prints the chosen name, or nothing to keep the current one. Uses the terminal
# directly because stdin is the script itself under `curl ... | bash`.
ask_hostname() {
    local reply
    while :; do
        printf '  Hostname, for example mac-mini-01 [%s]: ' "$(scutil --get LocalHostName 2>/dev/null)" >/dev/tty
        IFS= read -r reply </dev/tty || return
        [ -n "$reply" ] || return
        if valid_hostname "$reply"; then
            echo "$reply"
            return
        fi
        echo "  Use only letters, digits and '-'." >/dev/tty
    done
}

set_hostname() {
    local key
    for key in ComputerName LocalHostName HostName; do
        if [ "$(scutil --get "$key" 2>/dev/null)" != "$1" ]; then
            need_sudo
            sudo scutil --set "$key" "$1" || fail "Could not set $key."
        fi
    done
    echo "  ✓  Hostname: $1"
}

# On a Mac mini this is the only power source; on a laptop, battery is left alone.
disable_sleep() {
    local current
    current="$(pmset -g custom | awk '/^AC Power/{ac=1; next} /^[^ ]/{ac=0} ac && $1 == "sleep"{print $2}')"
    if [ "$current" != 0 ]; then
        need_sudo
        sudo pmset -c sleep 0 || fail "Could not turn off sleep."
    fi
    echo "  ✓  Never sleeps while plugged in"
}

# Open the Sharing pane on this Mac and wait until PORT answers.
wait_for_switch() {
    local port="$1" label="$2" waited=0
    echo "     Turn it on in the window that opens now on this Mac's own screen:"
    echo "       System Settings > General > Sharing > $label"
    echo "     Waiting up to 5 minutes (Ctrl-C to stop) ..."
    open "x-apple.systempreferences:com.apple.Sharing-Settings.extension" >/dev/null 2>&1
    until port_open "$port"; do
        [ "$waited" -ge 300 ] && fail "$label is still off. Turn it on, then run this again."
        sleep 3
        waited=$((waited + 3))
    done
}

enable_ssh() {
    if ! port_open 22; then
        need_sudo
        # Needs Full Disk Access for Terminal, which a fresh Mac has not
        # granted. The exit code is not reliable, so check the port instead.
        sudo systemsetup -setremotelogin on >/dev/null 2>&1
        sleep 2
        if ! port_open 22; then
            echo "  !  macOS did not allow Terminal to turn on Remote Login."
            wait_for_switch 22 "Remote Login"
        fi
    fi
    echo "  ✓  Remote Login (SSH) is on"
}

# Only the switch in System Settings grants control of the screen. Starting the
# service with launchctl opens the port, but every login is then refused with
# "Screen Sharing is not permitted".
# No separate VNC password: those are limited to 8 characters. Screen Sharing
# accepts the macOS account instead.
enable_vnc() {
    if ! port_open 5900; then
        echo "  !  macOS only allows Screen Sharing to be turned on by hand."
        wait_for_switch 5900 "Screen Sharing"
    fi
    echo "  ✓  Screen Sharing (VNC) is running"
}

# How many of the two required permissions the Sharing switch has granted. Empty
# when the database cannot be read, as in Terminal without Full Disk Access.
screen_grants() {
    sqlite3 -readonly "/Library/Application Support/com.apple.TCC/TCC.db" \
        "select count(distinct service) from access where client = 'com.apple.screensharing.agent' and auth_value = 2 and service in ('kTCCServiceScreenCapture', 'kTCCServicePostEvent')" 2>/dev/null
}

# The group only exists when access is limited to selected users.
check_access() {
    dseditgroup -o read "$2" >/dev/null 2>&1 || return 0
    dseditgroup -o checkmember -m "$1" "$2" >/dev/null 2>&1 ||
        echo "  !  '$1' may not connect. Allow it in System Settings > General > Sharing > $3."
}

# Everything runs from main, called on the last line, so a download that is cut
# off halfway does nothing.
main() {
    local name="" vnc="" user host ip key
    while [ $# -gt 0 ]; do
        case "$1" in
            --vnc) vnc=1 ;;
            -*) fail "Unknown option '$1'. Usage: bootstrap.sh [--vnc] [HOSTNAME]" ;;
            *)
                [ -z "$name" ] || fail "Only one hostname can be given."
                name="$1"
                ;;
        esac
        shift
    done
    [ "$(uname -s)" = Darwin ] || fail "This script only runs on macOS."
    [ "$(id -u)" -ne 0 ] || fail "Run this as your normal account, without sudo."
    if [ -n "$name" ]; then
        valid_hostname "$name" ||
            fail "Invalid hostname '$name': use letters, digits and '-' (for example mac-mini-01)."
    fi
    user="$(id -un)"
    case " $(id -Gn) " in
        *" admin "*) ;;
        *) fail "Account '$user' is not an administrator. macstrap needs one." ;;
    esac

    echo ""
    echo "  macstrap bootstrap"
    echo "  =================="
    echo ""
    if [ -z "$name" ] && [ -z "${SSH_CONNECTION:-}" ] && { : >/dev/tty; } 2>/dev/null; then
        name="$(ask_hostname)"
    fi
    [ -z "$name" ] || set_hostname "$name"
    disable_sleep
    enable_ssh
    [ -z "$vnc" ] || enable_vnc

    check_access "$user" com.apple.access_ssh "Remote Login"
    if port_open 5900; then
        if [ "$(screen_grants)" != 2 ]; then
            echo "  !  Could not confirm that macOS allows Screen Sharing logins. If one says"
            echo "     \"not permitted\", turn it off and on again on this Mac in"
            echo "     System Settings > General > Sharing."
        fi
        # Remote Management replaces Screen Sharing and has its own user list.
        if pgrep -x ARDAgent >/dev/null 2>&1; then
            echo "  ✓  Remote Management is on and provides Screen Sharing"
        else
            check_access "$user" com.apple.access_screensharing "Screen Sharing"
        fi
    fi

    host="$(scutil --get LocalHostName 2>/dev/null).local"
    ip="$(ipconfig getifaddr "$(route -n get default 2>/dev/null | awk '/interface:/{print $2}')" 2>/dev/null)"
    key="$(ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub 2>/dev/null | awk '{print $2}')"

    echo ""
    echo "  HOST     $host"
    echo "  USER     $user"
    echo "  IP       ${ip:-unknown}"
    ! port_open 5900 || echo "  VNC      vnc://$user@$host"
    [ -z "$key" ] || echo "  SSH KEY  $key"
    echo ""
    if [ -n "${SSH_CONNECTION:-}" ]; then
        echo "  Next, on the computer that will manage this Mac:"
        echo "    pipx install --include-deps 'macstrap[remote]'"
        echo "    macstrap init --dir ${host%.local}      # config files for this Mac, edit them"
        echo "    macstrap ssh-auth $host --user $user"
        echo "    macstrap run --check --dir ${host%.local} $host      # preview"
        echo "    macstrap run --dir ${host%.local} $host"
    else
        echo "  Next, run this on the computer that will manage this Mac."
        echo "  It shows this result there, with the commands to continue:"
        echo "    ssh $user@$host 'curl -fsSL $URL | bash'"
    fi
    echo ""
}

main "$@"
