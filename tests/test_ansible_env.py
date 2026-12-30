"""The DSA notice from ansible-core's dependencies is hidden, nothing else."""

import subprocess
import sys

import pytest

from macstrap.commands.run import _ansible_env


@pytest.mark.parametrize("user_filter", [None, "default"])
def test_only_the_dsa_notice_is_hidden(monkeypatch, user_filter):
    monkeypatch.delenv("PYTHONWARNINGS", raising=False)
    if user_filter:
        monkeypatch.setenv("PYTHONWARNINGS", user_filter)
    code = (
        "import warnings\n"
        "warnings.warn('DSA is deprecated and support will be removed', UserWarning)\n"
        "warnings.warn('something else', UserWarning)\n"
    )
    r = subprocess.run([sys.executable, "-c", code], env=_ansible_env(),
                       capture_output=True, text=True)
    assert "DSA is deprecated" not in r.stderr
    assert "something else" in r.stderr
