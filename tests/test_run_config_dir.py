"""`macstrap run` must not treat an unrelated directory as its config."""

import pytest
from click.testing import CliRunner

from macstrap import compat
from macstrap.commands import run


@pytest.fixture
def invoke(monkeypatch, tmp_path):
    class Reached(Exception):
        """The config check passed; stop before touching the credential store."""

    monkeypatch.setattr(compat, "require_remote", lambda: None)
    monkeypatch.chdir(tmp_path)

    class Store:
        def get_target(self):
            raise Reached

    monkeypatch.setattr(run, "get_store", Store)
    return lambda *args: CliRunner().invoke(run.cmd_run, list(args)), Reached


def test_stops_in_a_directory_without_config(invoke):
    call, _ = invoke
    result = call()
    assert result.exit_code == 1
    assert "macstrap init --dir my-mac" in result.output


@pytest.mark.parametrize("name", ["settings.toml", "packages-brew.txt"])
def test_current_directory_with_config_is_accepted(invoke, tmp_path, name):
    call, reached = invoke
    (tmp_path / name).touch()
    assert isinstance(call().exception, reached)


def test_explicit_dir_is_accepted(invoke, tmp_path):
    call, reached = invoke
    (tmp_path / "empty").mkdir()
    assert isinstance(call("--dir", "empty").exception, reached)
