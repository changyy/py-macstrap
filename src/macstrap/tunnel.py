"""Cloudflare Tunnel support: token parsing and a read-only health check.

The check is shared by the cloudflared role (waits for the tunnel to come up)
and `macstrap verify`.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import shlex

TOKEN_ENV = "MACSTRAP_CLOUDFLARED_TOKEN"
DAEMON_DIR = "/Library/LaunchDaemons"
SUPPORT_DIR = "/Library/Application Support/com.cloudflare.cloudflared"

# Prints one line per check: TUN:ok|fail:<detail>. Needs no sudo: the token is
# never read, only its owner and mode.
_CHECK_FUNCTION = r"""
check_tunnel() {
  local name="$1" plist="$2/com.cloudflare.cloudflared.plist" token="$3/token"
  local port ready="" answer mode
  ok() { echo "TUN:ok:$1"; }
  fail() { echo "TUN:fail:$1"; }
  if [ ! -f "$plist" ]; then fail "cloudflared is not installed as a system service"; return; fi
  for port in 20241 20242 20243 20244 20245; do
    ready=$(curl -s -m 3 "http://localhost:$port/ready" 2>/dev/null </dev/null \
      | sed -n 's/.*"readyConnections":\([0-9]*\).*/\1/p')
    [ -n "$ready" ] && break
  done
  case "$ready" in
    "") fail "cloudflared is not running" ;;
    0) fail "cloudflared is running but not connected to Cloudflare" ;;
    *) ok "connected to Cloudflare" ;;
  esac
  if grep -q -- "--dns-resolver-addrs" "$plist"; then ok "cloudflared uses the local DNS"
  else fail "cloudflared does not use the local DNS"; fi
  answer=$(dig +short +time=2 +tries=1 @127.0.0.1 "$name" A 2>/dev/null </dev/null \
    | grep -E '^[0-9.]+$' | head -1)
  if [ -z "$answer" ]; then fail "the local DNS does not know $name"
  elif ifconfig | grep -qF "inet $answer "; then ok "$name points to this Mac"
  else fail "$name points to $answer, which is not an address of this Mac"; fi
  mode=$(stat -f '%Su %Lp' "$token" 2>/dev/null)
  if [ "$mode" = "root 600" ]; then ok "only root can read the token"
  else fail "token file is missing or readable by others (${mode:-missing})"; fi
}
"""


def build_check_script(
    hostname: str | None, daemon_dir: str = DAEMON_DIR, support_dir: str = SUPPORT_DIR
) -> str:
    """Return a bash script that checks the tunnel, or "" without a hostname."""
    if not hostname:
        return ""
    args = " ".join(shlex.quote(a) for a in (hostname, daemon_dir, support_dir))
    return f"{_CHECK_FUNCTION}\ncheck_tunnel {args}\n"


def parse_check_output(stdout: str) -> list[tuple[bool, str]]:
    """Return (ok, detail) per check. No result at all counts as a failure."""
    results = []
    for line in stdout.splitlines():
        parts = line.strip().split(":", 2)
        if len(parts) == 3 and parts[0] == "TUN":
            results.append((parts[1] == "ok", parts[2]))
    return results or [(False, "no result from the check")]


def parse_token(text: str) -> str | None:
    """Find the tunnel token in what the user pasted (token or whole command)."""
    for candidate in re.findall(r"eyJ[A-Za-z0-9+/_=-]+", text):
        padded = candidate.rstrip("=") + "=" * (-len(candidate.rstrip("=")) % 4)
        try:
            data = json.loads(base64.b64decode(padded, altchars=b"-_" if re.search(
                r"[-_]", candidate) else None))
        except (binascii.Error, ValueError):
            continue
        # account, tunnel ID and secret
        if isinstance(data, dict) and {"a", "t", "s"} <= data.keys():
            return candidate
    return None
