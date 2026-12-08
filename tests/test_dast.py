import json
import subprocess
from pathlib import Path

import pytest

from scripts import dast


def scanner_stub(monkeypatch, output, *, returncode=0, risk=0, write_report=True, timeout=False):
    state_paths = []
    removed = []

    def run(command, **kwargs):
        if command[:3] == ["docker", "rm", "-f"]:
            removed.append(command[3])
            return subprocess.CompletedProcess(command, 0)
        assert command[:2] == ["docker", "run"]
        state_mount = next(argument for argument in command if argument.endswith(":/zap/state:rw"))
        state = Path(state_mount.removesuffix(":/zap/state:rw"))
        state_paths.append(state)
        (state / "zap.out").write_text("synthetic scanner startup log")
        assert kwargs["env"]["KUBBI_DAST_TOKEN"] == "synthetic-fixture-token"
        assert "synthetic-fixture-token" not in command
        if timeout:
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        if write_report:
            (output / "gateway.json").write_text(
                json.dumps(
                    {
                        "site": [
                            {
                                "alerts": [
                                    {
                                        "pluginid": "12345",
                                        "riskcode": str(risk),
                                        "riskdesc": "synthetic alert",
                                        "name": "synthetic alert",
                                    }
                                ]
                            }
                        ]
                    }
                )
            )
        return subprocess.CompletedProcess(command, returncode)

    monkeypatch.setattr(dast.subprocess, "run", run)
    return state_paths, removed


@pytest.mark.parametrize("returncode", [0, 1, 2])
@pytest.mark.parametrize("risk", [0, 1])
def test_scan_preserves_reports_but_removes_private_state(tmp_path, monkeypatch, returncode, risk):
    state_paths, removed = scanner_stub(monkeypatch, tmp_path, returncode=returncode, risk=risk)
    alerts = dast.scan(dast.GATEWAY, "synthetic-fixture-token", "gateway", ["/"], tmp_path)
    assert len(alerts) == 1
    assert (tmp_path / "gateway-startup.log").read_text() == "synthetic scanner startup log"
    assert (tmp_path / "gateway.json").is_file()
    assert len(removed) == 1
    assert not state_paths[0].exists()


@pytest.mark.parametrize("risk", [2, 3])
def test_scan_still_blocks_medium_and_high_alerts(tmp_path, monkeypatch, risk):
    scanner_stub(monkeypatch, tmp_path, risk=risk)
    with pytest.raises(RuntimeError, match="medium/high"):
        dast.scan(dast.GATEWAY, "synthetic-fixture-token", "gateway", ["/"], tmp_path)


@pytest.mark.parametrize("returncode", [0, 3, 125])
def test_scan_cannot_accept_a_report_from_a_previous_run(tmp_path, monkeypatch, returncode):
    (tmp_path / "gateway.json").write_text('{"site": []}')
    state_paths, removed = scanner_stub(monkeypatch, tmp_path, returncode=returncode, write_report=False)
    with pytest.raises(RuntimeError, match=f"exit {returncode}"):
        dast.scan(dast.GATEWAY, "synthetic-fixture-token", "gateway", ["/"], tmp_path)
    assert not (tmp_path / "gateway.json").exists()
    assert (tmp_path / "gateway-startup.log").is_file()
    assert len(removed) == 1
    assert not state_paths[0].exists()


def test_scan_timeout_still_removes_container_and_state(tmp_path, monkeypatch):
    state_paths, removed = scanner_stub(monkeypatch, tmp_path, timeout=True)
    with pytest.raises(subprocess.TimeoutExpired):
        dast.scan(dast.GATEWAY, "synthetic-fixture-token", "gateway", ["/"], tmp_path)
    assert len(removed) == 1
    assert not state_paths[0].exists()
    assert (tmp_path / "gateway-startup.log").is_file()
