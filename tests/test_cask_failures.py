"""A failed cask must not stop the run, but must fail it at the end."""

from __future__ import annotations


def test_failed_cask_fails_run_after_other_roles(fake_mac) -> None:
    fake_mac.install_brew()
    r = fake_mac.run(
        roles={"homebrew": True, "shell": True},
        homebrew_casks=["broken-one", "iterm2", "broken-two"],
    )
    assert "homebrew_cask iterm2" in fake_mac.calls()
    assert (fake_mac.home / ".zshrc").exists()  # later roles still ran
    assert r.returncode != 0
    assert "Cask install failed: broken-one, broken-two" in r.stdout


def test_successful_casks(fake_mac) -> None:
    fake_mac.install_brew()
    r = fake_mac.run(roles={"homebrew": True}, homebrew_casks=["iterm2"])
    assert r.returncode == 0, r.stdout + r.stderr
