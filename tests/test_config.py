"""settings.toml loading, layering and validation."""

from __future__ import annotations

from pathlib import Path

import click
import pytest
from click.testing import CliRunner

from macstrap.commands.init import TEMPLATES
from macstrap.commands.run import cmd_run
from macstrap.config import ROLE_DEFAULTS, load_settings


def write(root: Path, name: str, text: str) -> Path:
    d = root / name
    d.mkdir()
    (d / "settings.toml").write_text(text)
    return d


def test_defaults_without_settings_file(tmp_path: Path) -> None:
    s = load_settings([tmp_path])
    assert s.roles == ROLE_DEFAULTS
    assert s.warnings == []


def test_later_dir_overrides_only_the_keys_it_sets(tmp_path: Path) -> None:
    base = write(tmp_path, "base", "[roles]\nnvm = true\nappstore = false\n")
    host = write(tmp_path, "host", "[roles]\nappstore = true\n")
    s = load_settings([base, host])
    assert s.roles["nvm"] is True
    assert s.roles["appstore"] is True


def test_unknown_keys_warn_with_a_suggestion(tmp_path: Path) -> None:
    d = write(tmp_path, "a", "[roles]\nhomebrw = false\n[rolse]\nx = 1\n")
    s = load_settings([d])
    assert s.roles == ROLE_DEFAULTS
    text = "\n".join(s.warnings)
    assert "role 'homebrw' ignored (did you mean 'homebrew'?)" in text
    assert "section 'rolse' ignored (did you mean 'roles'?)" in text


@pytest.mark.parametrize("body, message", [
    ('[roles]\nhomebrew = "false"\n', "must be true or false"),
    ("roles = 1\n", "must be a table"),
    ("[roles\n", "invalid TOML"),
])
def test_invalid_files_are_errors(tmp_path: Path, body: str, message: str) -> None:
    d = write(tmp_path, "a", body)
    with pytest.raises(click.ClickException, match=message):
        load_settings([d])


def test_init_template_is_valid(tmp_path: Path) -> None:
    s = load_settings([write(tmp_path, "a", TEMPLATES["settings.toml"])])
    assert s.warnings == []


def test_run_rejects_a_missing_config_dir(tmp_path: Path) -> None:
    r = CliRunner().invoke(cmd_run, ["--dir", str(tmp_path / "typo"), "host"])
    assert r.exit_code == 2
    assert "does not exist" in r.output
