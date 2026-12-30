"""An open VNC port is not proof that macOS accepts a login."""

import pytest
from click.testing import CliRunner

from macstrap import screensharing
from macstrap.commands import verify

CASES = [
    (dict(port_open=False), "off"),
    (dict(port_open=True, grants="2"), "ok"),
    (dict(port_open=True, grants="2", managed=True), "managed"),
    (dict(port_open=True, grants="0"), "blocked"),
    (dict(port_open=True, grants=""), "unknown"),
]


@pytest.mark.parametrize("setup, state", CASES)
def test_run_reports_the_state(fake_mac, setup, state) -> None:
    fake_mac.set_vnc(**setup)
    r = fake_mac.run(check=state == "blocked")
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"Screen Sharing (VNC): {screensharing.MESSAGES[state]}" in r.stdout


@pytest.mark.parametrize("setup, state", CASES)
def test_verify_reports_without_failing(fake_mac, monkeypatch, tmp_path, setup, state) -> None:
    fake_mac.set_vnc(**setup)
    real_run = verify.subprocess.run

    def run(cmd, input, **kwargs):
        script = input.replace('export PATH="', f'export PATH="{fake_mac.fakebin}:', 1)
        return real_run(["bash", "-s"], input=script, **kwargs)

    monkeypatch.setattr(verify.subprocess, "run", run)
    config = tmp_path / "config"
    config.mkdir()
    r = CliRunner().invoke(verify.cmd_verify, ["tester@fakemac", "--dir", str(config)])
    assert r.exit_code == 0, r.output
    assert " ".join(screensharing.MESSAGES[state].split()) in " ".join(r.output.split())
