"""Local sandbox helpers: scripts/sandbox_state.py, instance name and sandbox detection."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from scripts.sandbox_state import MARKER, OLD_VERSION, SandboxError, main, simulate_update

from reefkit_launcher.app import instance_name
from reefkit_launcher.core.detection import Probes, detect
from reefkit_launcher.core.storage import InstallRecord
from reefkit_launcher.paths import AppPaths, is_sandbox, sandbox_isolated


def _sandbox(tmp_path, installs):
    (tmp_path / MARKER).write_text("test", encoding="utf-8")
    state = {
        "installs": installs,
        "seen_notes": {"shrimpit": "1.1.0"},
        "notified": {"shrimpit": "1.1.0", "manta-layers": "1.0.0"},
        "postponed": {"shrimpit": "1.1.0"},
    }
    (tmp_path / "state.json").write_text(json.dumps(state), encoding="utf-8")
    return tmp_path


def _portable(version="1.1.0"):
    return {"kind": "portable", "executable": "C:/x/ShrimpIt.exe", "version": version}


def test_simulate_update_marks_old_version_and_clears_marks(tmp_path):
    sandbox = _sandbox(tmp_path, {"shrimpit": _portable()})
    assert simulate_update(sandbox, "shrimpit") == "1.1.0"
    state = json.loads((sandbox / "state.json").read_text(encoding="utf-8"))
    assert state["installs"]["shrimpit"]["version"] == OLD_VERSION
    assert "shrimpit" not in state["notified"] and "shrimpit" not in state["seen_notes"]
    assert "shrimpit" not in state["postponed"]
    assert state["notified"]["manta-layers"] == "1.0.0"  # other apps untouched


def test_simulate_update_refuses_folder_without_marker(tmp_path):
    (tmp_path / "state.json").write_text(json.dumps({"installs": {"shrimpit": _portable()}}), encoding="utf-8")
    with pytest.raises(SandboxError):
        simulate_update(tmp_path, "shrimpit")
    state = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert state["installs"]["shrimpit"]["version"] == "1.1.0"


@pytest.mark.parametrize(
    "installs",
    [{}, {"shrimpit": {"kind": "installer", "executable": "C:/x/ShrimpIt.exe", "version": "1.1.0"}}],
)
def test_simulate_update_refuses_missing_or_real_installation(tmp_path, installs):
    sandbox = _sandbox(tmp_path, installs)
    assert main(["simulate-update", str(sandbox), "shrimpit"]) == 1


def test_sandbox_is_isolated_unless_system_apps_requested(tmp_path, monkeypatch):
    monkeypatch.delenv("REEFKIT_SANDBOX_SYSTEM", raising=False)
    monkeypatch.delenv("REEFKIT_HOME", raising=False)
    assert not sandbox_isolated()  # the real profile always sees the PC's installations
    monkeypatch.setenv("REEFKIT_HOME", str(tmp_path))
    assert sandbox_isolated()
    monkeypatch.setenv("REEFKIT_SANDBOX_SYSTEM", "1")
    assert not sandbox_isolated()


def test_isolated_probes_ignore_system_installations(tmp_path):
    exe = tmp_path / "Programs" / "ShrimpIt.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"MZ")
    app = SimpleNamespace(
        id="shrimpit",
        executable_name="ShrimpIt.exe",
        installer=SimpleNamespace(app_id="{X}", uninstall_key="", default_directory=str(exe.parent)),
    )

    def probes(include_system):
        return Probes(
            uninstall_entries=lambda _a, _k: [{"InstallLocation": str(exe.parent), "DisplayVersion": "1.1.0"}],
            file_version=lambda _p: None,
            expand=lambda path: path,
            include_system=include_system,
        )

    assert detect(app, None, probes(True)).kind == "installer"
    assert detect(app, None, probes(False)) is None
    record = InstallRecord("portable", str(exe), "1.1.0", str(exe.parent))
    assert detect(app, record, probes(False)).kind == "portable"  # the sandbox's own installs still count


def test_sandbox_detection_and_instance_name(tmp_path, monkeypatch):
    monkeypatch.delenv("REEFKIT_HOME", raising=False)
    assert not is_sandbox()
    monkeypatch.setenv("REEFKIT_HOME", str(tmp_path))
    assert is_sandbox()
    assert AppPaths.default().home == tmp_path
    real, sandbox = instance_name(), instance_name(tmp_path)
    assert sandbox.startswith(real + "-sandbox-")
    assert instance_name(tmp_path / "other") != sandbox
