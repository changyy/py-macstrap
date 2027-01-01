"""Git settings of the SSH user: author, protected branches, GitHub token.

Used by `macstrap run` (git role) and `macstrap verify`. Only what is declared is
compared or changed; other Git settings are kept.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass, field


@dataclass
class GitSettings:
    user_name: str | None = None
    user_email: str | None = None
    protect_branches: list[str] = field(default_factory=list)
    github_token: str | None = None  # name of a [secrets] keychain item

    def declared(self) -> list[str]:
        return [name for name, value in vars(self).items() if value]


HOOK_PATH = ".local/bin/macstrap-protect-branches"
HELPER_PATH = ".local/bin/macstrap-github-credential"

_HOOK = r"""#!/bin/bash
# Written by macstrap. Git pre-push hook: refuses to overwrite or delete these
# branches on the remote. Guards against mistakes; `git push --no-verify` skips it.
rc=0
while read -r _ local_oid remote_ref remote_oid; do
  case "$remote_ref" in
    @PATTERN@) branch=${remote_ref#refs/heads/} ;;
    *) continue ;;
  esac
  if [[ "$local_oid" =~ ^0+$ ]]; then
    echo "BLOCKED: this push would delete $branch." >&2
    rc=1
  elif [[ ! "$remote_oid" =~ ^0+$ ]] &&
    ! git merge-base --is-ancestor "$remote_oid" "$local_oid" 2>/dev/null; then
    echo "BLOCKED: this push would overwrite commits on $branch. Pull and merge first." >&2
    rc=1
  fi
done
exit $rc
"""

# Arguments: <keychain item> get|store|erase. Git reads the answer from stdout.
_HELPER = r"""#!/bin/bash
# Written by macstrap. Git credential helper: reads the GitHub token from the
# macstrap keychain. The token is never written anywhere else.
[ "$2" = get ] || exit 0
unlock="$HOME/.local/bin/macstrap-unlock"
token() {
  security find-generic-password -a "$1" -s "$1" -w \
    "$HOME/Library/Keychains/macstrap.keychain-db" 2>/dev/null
}
if ! password=$(token "$1"); then
  # An SSH session has to unlock the keychain once. Ask only if somebody is there.
  if [ -t 2 ] && [ "$GIT_TERMINAL_PROMPT" != 0 ] && [ -x "$unlock" ]; then
    echo "The GitHub token is locked. Enter the login password of this Mac." >&2
    "$unlock" >&2
  fi
  if ! password=$(token "$1"); then
    echo "Cannot read the GitHub token. Run ~/.local/bin/macstrap-unlock and try again." >&2
    echo quit=1
    exit 0
  fi
fi
echo username=x-access-token
echo "password=$password"
"""

# Prints one GIT:<item>:ok|todo|blocked:<text> line per item. With apply=1 it
# first changes what differs. Needs only bash and git.
_FUNCTIONS = r"""
PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
git_differs=0
git_config() {  # <key> <value>...: exactly these values, in this order
  local key="$1" value; shift
  [ "$(git config --global --get-all "$key"; echo .)" = "$(printf '%s\n' "$@"; echo .)" ] && return
  [ "$apply" = 1 ] || { git_differs=1; return; }
  git config --global --unset-all "$key" 2>/dev/null
  for value in "$@"; do git config --global --add "$key" "$value" || git_differs=1; done
}
git_config_has() {  # <key> <value>: among others that are kept
  git config --global --get-all "$1" | grep -qxF -- "$2" && return
  [ "$apply" = 1 ] && git config --global --add "$1" "$2" || git_differs=1
}
git_file() {  # <path below home> <content>
  local path="$HOME/$1"
  [ -x "$path" ] && [ "$(cat "$path")" = "$2" ] && return
  [ "$apply" = 1 ] || { git_differs=1; return; }
  mkdir -p "$(dirname "$path")" && printf '%s\n' "$2" > "$path.new" \
    && chmod 755 "$path.new" && mv -f "$path.new" "$path" || git_differs=1
}
git_result() {
  if [ "$git_differs" = 0 ]; then echo "GIT:$1:ok:"; else echo "GIT:$1:todo:differs"; fi
  git_differs=0
}
git_has_config_hooks() {  # Git 2.54 and newer
  git version | awk '{ split($3, v, "."); exit !(v[1] > 2 || (v[1] == 2 && v[2] >= 54)) }'
}
"""


def _call(function: str, *args: str) -> str:
    return " ".join([function, *(shlex.quote(a) for a in args)])


def build_script(git: GitSettings, apply: bool = False) -> str:
    """Return bash that compares (or applies) the settings, or "" if none are declared."""
    if not git.declared():
        return ""
    lines = [_FUNCTIONS, f"apply={int(apply)}"]
    if git.user_name:
        lines += [_call("git_config", "user.name", git.user_name), "git_result user_name"]
    if git.user_email:
        lines += [_call("git_config", "user.email", git.user_email), "git_result user_email"]
    if git.protect_branches:
        pattern = " | ".join(f"refs/heads/{b}" for b in git.protect_branches)
        lines += [
            "if git_has_config_hooks; then",
            _call("git_file", HOOK_PATH, _HOOK.replace("@PATTERN@", pattern).rstrip("\n")),
            _call("git_config", "hook.macstrap-protect-branches.event", "pre-push"),
            _call("git_config", "hook.macstrap-protect-branches.command", f"~/{HOOK_PATH}"),
            "git_result protect_branches",
            "else",
            'echo "GIT:protect_branches:blocked:needs Git 2.54 or newer, found $(git version);'
            ' add git to packages-brew.txt"',
            "fi",
        ]
    if git.github_token:
        lines += [
            _call("git_file", HELPER_PATH, _HELPER.rstrip("\n")),
            # The empty value drops other helpers such as osxkeychain, which
            # would copy the token into the login keychain.
            _call("git_config", "credential.https://github.com.helper", "",
                  f"!~/{HELPER_PATH} {shlex.quote(git.github_token)}"),
            _call("git_config_has", "url.https://github.com/.insteadOf", "git@github.com:"),
            _call("git_config_has", "url.https://github.com/.insteadOf", "ssh://git@github.com/"),
            "git_result github_token",
        ]
    return "\n".join(lines) + "\n"


def parse_output(stdout: str, git: GitSettings) -> dict[str, tuple[bool, str]]:
    """Map each declared setting to (ok, detail)."""
    results = {name: (False, "no result from the check") for name in git.declared()}
    for line in stdout.splitlines():
        parts = line.strip().split(":", 3)
        if len(parts) == 4 and parts[0] == "GIT" and parts[1] in results:
            results[parts[1]] = (parts[2] == "ok", parts[3])
    return results
