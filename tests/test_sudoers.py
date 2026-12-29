"""Temporary NOPASSWD sudo grants must never outlive a run."""

from __future__ import annotations

import pytest


def _leftovers(fake_mac) -> list[str]:
    return [p.name for p in fake_mac.sudoers.iterdir()]


def test_homebrew_grant_removed_on_success(fake_mac) -> None:
    fake_mac.install_brew()
    r = fake_mac.run(roles={"homebrew": True}, homebrew_casks=["iterm2"])
    assert r.returncode == 0, r.stdout + r.stderr
    assert "homebrew_cask iterm2" in fake_mac.calls()
    assert _leftovers(fake_mac) == []


def test_homebrew_grant_removed_when_install_fails(fake_mac) -> None:
    fake_mac.install_brew()
    r = fake_mac.run(
        roles={"homebrew": True}, homebrew_packages=["broken-formula"], homebrew_casks=["iterm2"]
    )
    assert r.returncode != 0
    assert "homebrew broken-formula" in fake_mac.calls()
    assert _leftovers(fake_mac) == []


def test_mas_grant_removed_when_install_fails(fake_mac) -> None:
    fake_mac.install_brew()
    fake_mac.install_mas(install_rc=1)
    r = fake_mac.run(roles={"appstore": True}, appstore_apps=["497799835"])
    assert r.returncode != 0
    assert "mas install 497799835" in fake_mac.calls()
    assert _leftovers(fake_mac) == []


@pytest.mark.parametrize("check", [False, True])
def test_stale_grants_from_older_versions(fake_mac, check: bool) -> None:
    """Cleaned up even when the roles that created them are disabled."""
    names = {"99-macstrap-homebrew", "99-macstrap-mas"}
    for name in names:
        (fake_mac.sudoers / name).write_text("tester ALL=(ALL) NOPASSWD: ALL\n")
    (fake_mac.sudoers / "unrelated").write_text("# keep\n")
    r = fake_mac.run(check=check)
    assert r.returncode == 0, r.stdout + r.stderr
    expected = names | {"unrelated"} if check else {"unrelated"}
    assert set(_leftovers(fake_mac)) == expected


def test_appstore_role_with_no_apps(fake_mac) -> None:
    fake_mac.install_brew()
    fake_mac.install_mas()
    r = fake_mac.run(roles={"appstore": True})
    assert r.returncode == 0, r.stdout + r.stderr
    assert _leftovers(fake_mac) == []
