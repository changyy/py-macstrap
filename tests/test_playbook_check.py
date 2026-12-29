"""`macstrap run --check` must preview without failing or changing anything."""

from __future__ import annotations

ALL_BREW_ROLES = {"homebrew": True, "appstore": True, "scripts": True, "shell": True,
                  "openjdk": True, "docker": True, "nvm": True, "pip": True}


def test_check_on_configured_mac(fake_mac) -> None:
    fake_mac.install_brew()
    fake_mac.install_mas()
    r = fake_mac.run(
        check=True,
        roles=ALL_BREW_ROLES,
        homebrew_packages=["jq"],
        homebrew_casks=["iterm2"],
        appstore_apps=["497799835"],
        script_installs=[{"url": "https://example.invalid/i.sh", "check": "false"}],
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert fake_mac.calls() == ["mas list"]
    assert list(fake_mac.sudoers.iterdir()) == []
    assert not (fake_mac.home / ".zshrc").exists()


def test_check_before_homebrew_is_installed(fake_mac) -> None:
    r = fake_mac.run(
        check=True,
        roles=ALL_BREW_ROLES,
        homebrew_packages=["jq"],
        homebrew_casks=["iterm2"],
        appstore_apps=["497799835"],
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "jq" in r.stdout and "iterm2" in r.stdout and "497799835" in r.stdout
    assert fake_mac.calls() == []


def test_check_without_xcode_clt_stops_after_bootstrap(fake_mac) -> None:
    """Without CLT there is no usable python3, so the main play cannot run."""
    fake_mac.clt_git.unlink()
    r = fake_mac.run(check=True, roles={"shell": True})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Xcode Command Line Tools are missing" in r.stdout
    assert "Deploy .zshrc" not in r.stdout


def test_real_run_still_applies(fake_mac) -> None:
    fake_mac.install_brew()
    r = fake_mac.run(roles={"homebrew": True, "shell": True}, homebrew_packages=["jq"])
    assert r.returncode == 0, r.stdout + r.stderr
    assert "homebrew jq" in fake_mac.calls()
    assert (fake_mac.home / ".zshrc").exists()
