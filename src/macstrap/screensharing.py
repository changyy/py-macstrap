"""Report whether Screen Sharing (VNC) on the target can really be used.

An open port is not enough: macOS refuses every login until the switch in
System Settings has granted control of the screen. This is only reported, never
changed, and never fails a run.
"""

from __future__ import annotations

# Prints one line "VNC:<state>". The TCC database is readable over SSH only when
# "Allow full disk access for remote users" is on; otherwise the state is unknown.
CHECK_SCRIPT = """\
check_screen_sharing() {
  local db="/Library/Application Support/com.apple.TCC/TCC.db" granted
  nc -z -w 2 localhost 5900 >/dev/null 2>&1 </dev/null || { echo "VNC:off"; return; }
  granted=$(sqlite3 -readonly "$db" "select count(distinct service) from access \
where client = 'com.apple.screensharing.agent' and auth_value = 2 \
and service in ('kTCCServiceScreenCapture', 'kTCCServicePostEvent')" 2>/dev/null </dev/null)
  case "$granted" in
    2) if pgrep -x ARDAgent >/dev/null 2>&1; then echo "VNC:managed"; else echo "VNC:ok"; fi ;;
    0|1) echo "VNC:blocked" ;;
    *) echo "VNC:unknown" ;;
  esac
}
check_screen_sharing
"""

MESSAGES: dict[str, str] = {
    "ok": "on",
    "managed": "on, through Remote Management",
    "off": "off",
    "blocked": (
        "running, but macOS refuses logins. On that Mac, turn Screen Sharing off and on again "
        "in System Settings > General > Sharing"
    ),
    "unknown": (
        "running, but not verified. If a login is refused, turn it off and on again on that Mac "
        "in System Settings > General > Sharing"
    ),
}


def parse_state(stdout: str) -> str:
    for line in stdout.splitlines():
        state = line.strip().partition("VNC:")[2]
        if line.strip().startswith("VNC:") and state in MESSAGES:
            return state
    return "unknown"
