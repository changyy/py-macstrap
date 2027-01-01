"""The git role sets only what is declared; the hook and the helper really work."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import click
import pytest

from macstrap.commands.verify import _print_git
from macstrap.config import load_settings
from macstrap.gitsetup import GitSettings, build_script

WANT = GitSettings("Example User", "user@example.com", ["main", "release/1.0"], "example-token")


def env(mac) -> dict[str, str]:
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "XDG_"))}
    return {**clean, "HOME": str(mac.home),
            "PATH": f"{mac.fakebin}:/opt/homebrew/bin:{os.environ['PATH']}"}


def git(mac, *args, cwd=None, ok=True, **extra) -> subprocess.CompletedProcess:
    r = subprocess.run(["git", *map(str, args)], cwd=cwd or mac.home, capture_output=True,
                       text=True, env={**env(mac), **extra.pop("env", {})}, **extra)
    assert not ok or r.returncode == 0, r.stdout + r.stderr
    return r


def verify(mac, wanted=WANT, script=None) -> bool:
    out = subprocess.run(["bash", "-s"], input=script or build_script(wanted),
                         capture_output=True, text=True, env=env(mac)).stdout
    return _print_git(out, wanted)


@pytest.fixture
def ready(fake_mac):
    """A Mac with everything in WANT applied (without the slow playbook)."""
    subprocess.run(["bash", "-c", build_script(WANT, apply=True)], check=True, env=env(fake_mac))
    if "blocked" in subprocess.run(["bash", "-c", build_script(WANT)], capture_output=True,
                                   text=True, env=env(fake_mac)).stdout:
        pytest.skip("needs Git 2.54 or newer")
    return fake_mac


def test_sets_what_differs_once_and_keeps_the_rest(fake_mac) -> None:
    url = "url.https://github.com/.insteadOf"
    git(fake_mac, "config", "--global", "alias.st", "status")
    git(fake_mac, "config", "--global", "user.name", "Old")
    git(fake_mac, "config", "--global", url, "gh:")
    before = (fake_mac.home / ".gitconfig").read_text()
    assert verify(fake_mac) is True

    r = fake_mac.run(git=WANT, check=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Would set: user_name, user_email, protect_branches, github_token" in r.stdout
    assert (fake_mac.home / ".gitconfig").read_text() == before
    assert not (fake_mac.home / ".local").exists()

    r = fake_mac.run(git=WANT)
    assert r.returncode == 0, r.stdout + r.stderr
    assert verify(fake_mac) is False
    assert git(fake_mac, "config", "--global", "user.name").stdout == "Example User\n"
    assert git(fake_mac, "config", "--global", "alias.st").stdout == "status\n"
    assert git(fake_mac, "config", "--global", "--get-all", url).stdout.splitlines() == [
        "gh:", "git@github.com:", "ssh://git@github.com/"]

    after = (fake_mac.home / ".gitconfig").read_text()
    r = fake_mac.run(git=WANT)
    assert "already correct" in r.stdout
    assert "changed=0" in r.stdout
    assert (fake_mac.home / ".gitconfig").read_text() == after


def test_nothing_declared_changes_nothing(fake_mac) -> None:
    r = fake_mac.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (fake_mac.home / ".gitconfig").exists()
    assert build_script(GitSettings()) == ""


def test_only_declared_settings_are_touched(fake_mac) -> None:
    only = GitSettings(user_name='O\'Brien "x" $HOME')
    subprocess.run(["bash", "-c", build_script(only, apply=True)], check=True, env=env(fake_mac))
    assert git(fake_mac, "config", "--global", "--list").stdout == 'user.name=O\'Brien "x" $HOME\n'
    assert verify(fake_mac, only) is False


def test_verify_sees_a_changed_hook(ready) -> None:
    assert verify(ready) is False
    (ready.home / ".local/bin/macstrap-protect-branches").write_text("#!/bin/bash\n")
    assert verify(ready) is True


def test_old_git_is_reported(fake_mac, capsys) -> None:
    fake_mac._script(fake_mac.fakebin / "git", "echo 'git version 2.50.1 (Apple Git-155)'")
    only = GitSettings(protect_branches=["main"])
    script = build_script(only).replace("/opt/homebrew/bin:/usr/local/bin:", "")
    assert verify(fake_mac, only, script) is True
    assert "needs Git 2.54 or newer" in " ".join(capsys.readouterr().out.split())


def test_hook_protects_only_the_declared_branches(ready) -> None:
    work, marker = ready.root / "work", ready.root / "own-hook-ran"
    git(ready, "init", "-q", "--bare", "-b", "main", ready.root / "remote.git")
    git(ready, "-C", ready.root / "remote.git", "config", "receive.denyDeleteCurrent", "ignore")
    git(ready, "init", "-q", "-b", "main", work)
    ready._script(work / ".git/hooks/pre-push", f'touch "{marker}"')

    def commit(text: str) -> None:
        git(ready, "commit", "-q", "--allow-empty", "-m", text, cwd=work)

    def push(*args: str) -> str:
        r = git(ready, "push", ready.root / "remote.git", *args, cwd=work, ok=False)
        return "blocked" if "BLOCKED" in r.stderr and r.returncode else (
            "ok" if r.returncode == 0 else r.stderr)

    commit("a")
    assert push("main", "main:release/1.0", "main:feature") == "ok"
    assert marker.exists()
    commit("b")
    assert push("main") == "ok"
    git(ready, "reset", "-q", "--hard", "HEAD~1", cwd=work)
    commit("c")
    assert push("--force", "main") == "blocked"
    assert push("+HEAD:main") == "blocked"
    assert push("--delete", "main") == "blocked"
    assert push("--delete", "release/1.0") == "blocked"
    git(ready, "commit", "-q", "--amend", "--allow-empty", "-m", "d", cwd=work)
    assert push("--force", "main:feature") == "ok"
    assert push("--delete", "feature") == "ok"


def fill(mac, host="github.com", **variables) -> subprocess.CompletedProcess:
    return git(mac, "credential", "fill", ok=False, input=f"protocol=https\nhost={host}\n\n",
               env={"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "", "SSH_ASKPASS": "", **variables})


def test_token_is_read_from_the_keychain_for_github_only(ready) -> None:
    ready._script(ready.fakebin / "security", '[ "$3 $5" = "example-token example-token" ] '
                  '&& [[ "$7" = */macstrap.keychain-db ]] && echo secret-value')
    assert "username=x-access-token\npassword=secret-value\n" in fill(ready).stdout
    assert "secret-value" not in fill(ready, host="gitlab.com").stdout
    assert "secret-value" not in (ready.home / ".gitconfig").read_text()


def test_locked_keychain_without_a_terminal_stops_with_advice(ready) -> None:
    ready._script(ready.fakebin / "security", "exit 36")
    ready._script(ready.home / ".local/bin/macstrap-unlock", f'echo unlock >> "{ready.log}"')
    r = fill(ready, GIT_TERMINAL_PROMPT="1")
    assert r.returncode != 0
    assert "Run ~/.local/bin/macstrap-unlock" in r.stderr
    assert "password=" not in r.stdout
    assert ready.calls() == []


def test_locked_keychain_in_a_terminal_is_unlocked_once(ready) -> None:
    state = ready.root / "unlocked"
    ready._script(ready.fakebin / "security", f'[ -e "{state}" ] && echo secret-value')
    ready._script(ready.home / ".local/bin/macstrap-unlock", f'echo noise; touch "{state}"')
    leader, follower = os.openpty()
    try:
        r = subprocess.run(
            [ready.home / ".local/bin/macstrap-github-credential", "example-token", "get"],
            stdout=subprocess.PIPE, stderr=follower, text=True, env=env(ready))
        assert r.stdout == "username=x-access-token\npassword=secret-value\n"
        assert "login password" in os.read(leader, 1000).decode()
    finally:
        os.close(leader)
        os.close(follower)


def _load(tmp_path: Path, *texts: str):
    dirs = []
    for i, text in enumerate(texts):
        dirs.append(tmp_path / str(i))
        dirs[-1].mkdir(exist_ok=True)
        (dirs[-1] / "settings.toml").write_text(text)
    return load_settings(dirs)


def test_settings_merge(tmp_path: Path) -> None:
    s = _load(tmp_path, '[git]\nuser_name = "A"\nprotect_branches = ["main"]\nusername = "x"\n',
              '[git]\nuser_name = "B"\ngithub_token = "git-hub"\n[secrets]\nkeychain = ["git-*"]\n')
    assert s.git == GitSettings("B", None, ["main"], "git-hub")
    assert "did you mean 'user_name'?" in s.warnings[0]


@pytest.mark.parametrize("body, message", [
    ('user_name = ""', "must be text"),
    ('user_name = "a\\nb"', "must be text"),
    ("user_email = 1", "must be text"),
    ('protect_branches = "main"', "list of branch names"),
    ('protect_branches = ["*"]', "list of branch names"),
    ('protect_branches = ["a) rm -rf ~ ;;"]', "list of branch names"),
    ('github_token = "example-token"', "not sent to this Mac"),
])
def test_mistakes_are_errors(tmp_path: Path, body: str, message: str) -> None:
    with pytest.raises(click.ClickException, match=message):
        _load(tmp_path, f"[git]\n{body}\n")
