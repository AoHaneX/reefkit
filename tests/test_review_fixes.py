"""Regression tests for the 2026-11-10 repository review: one test per fixed finding."""

from __future__ import annotations

import copy
import io
import sys
from pathlib import Path

import pytest

from reefkit_launcher.core import catalog as catalog_module
from reefkit_launcher.core import windows
from reefkit_launcher.core.detection import Installation
from reefkit_launcher.core.devaccess import NoInstallableAsset, PrivateApp, select_release
from reefkit_launcher.core.downloader import IntegrityError
from reefkit_launcher.core.github import AssetInfo
from reefkit_launcher.core.http import Response
from reefkit_launcher.core.installer import InstallError, InstallManager
from reefkit_launcher.core.storage import StateStore
from tests.conftest import CATALOG_DATA, ROOT
from tests.fakegh import FakeGh, narwhave_zip, write_config
from tests.test_ui_controller import ctl  # noqa: F401  (fixture)

sys.path.insert(0, str(ROOT))
import validate_catalog as validator

REPO = "AoHaneX/narwhave-tests"
ZIP = "Narwhave-v0.4.0-beta.1-win64.zip"


# 1. « Choisir l'exécutable… » used to crash on datetime.isoformat("seconds").
def test_manual_executable_is_recorded(ctl, tmp_path):  # noqa: F811
    exe = tmp_path / "elsewhere" / "ShrimpIt.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"MZ")
    assert ctl.set_manual_executable("shrimpit", exe) is None
    record = ctl.state.record("shrimpit")
    assert record.kind == "manual" and record.executable == str(exe) and "T" in record.installed_at
    assert ctl.view("shrimpit").installation.executable == exe


# 2. A test build without any SHA-256 is refused, like the public channel.
def test_test_build_without_any_hash_is_not_offered():
    release = {
        "tag_name": "v0.4.0-beta.1",
        "prerelease": True,
        "assets": [{"id": 1, "name": ZIP, "size": 10, "digest": None}],
    }
    with pytest.raises(NoInstallableAsset, match="aucune empreinte"):
        select_release([release], PrivateApp("narwhave", REPO, "prerelease", "Narwhave-*-win64.zip"))


def test_test_build_with_checksums_not_listing_it_is_refused(tmp_path):
    gh = FakeGh()
    gh.release(
        REPO, "v0.4.0-beta.1", {ZIP: narwhave_zip(), "SHA256SUMS.txt": b"0" * 64 + b"  other.zip\n"}, digest=False
    )
    write_config(tmp_path, {"narwhave": {"repository": REPO, "asset_pattern": "Narwhave-*-win64.zip"}})
    access = gh.access(tmp_path)
    config, release = access.prepare("narwhave")
    with pytest.raises(IntegrityError, match="Aucune empreinte"):
        access.fetcher(config, release)(AssetInfo(ZIP, release.asset.size, "", None), lambda p: None, lambda: False)
    assert not list((tmp_path / "Downloads").glob("*"))


# 3. The validator enforces the launcher's owner and channel rules.
@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d.update(repository="Someone/Shrimp-it"), "non autorisé"),
        (lambda d: d.update(channel="beta"), "channel"),
    ],
)
def test_validator_mirrors_launcher_rules(change, message):
    data = copy.deepcopy(CATALOG_DATA)
    change(next(app for app in data["applications"] if app["id"] == "shrimpit")["distribution"])
    report = validator.Report()
    validator.check_catalog(data, report)
    assert any(message in error for error in report.errors), report.errors


def test_validator_and_launcher_allow_the_same_owners():
    assert set(validator.ALLOWED_OWNERS) == set(catalog_module.ALLOWED_OWNERS)


# 4. When Windows cannot list processes, an application is assumed to be open.
def test_process_check_failure_blocks_in_place_updates(tmp_path):
    def unavailable(folder):
        raise windows.ProcessListUnavailable("EnumProcesses failed")

    manager = InstallManager(
        tmp_path / "Apps",
        tmp_path / "dl",
        tmp_path / "logs",
        None,
        StateStore(tmp_path / "s.json"),
        running=unavailable,
    )
    current = Installation("portable", tmp_path / "a.exe", "1.0.0", tmp_path, "test")
    assert manager.is_running(tmp_path) is True
    with pytest.raises(InstallError, match="Impossible de vérifier"):
        manager.ensure_not_running(current)


# 5. Small text answers are read with a bound.
def test_bounded_read_never_loads_an_oversized_body():
    stream = io.BytesIO(b"x" * (3 * 1024 * 1024))
    body = Response(200, {}, _stream=stream).read(limit=1024)
    assert len(body) == 1025 and stream.tell() == 1025


def test_unbounded_read_is_unchanged():
    assert Response(200, {}, _body=b"abc").read() == b"abc"
    assert Response(200, {}, _stream=io.BytesIO(b"abc")).read() == b"abc"


# 6. Rollback runs through the task runner (asserted by test_ui_controller, which now waits for it).
def test_rollback_is_a_background_task():
    source = (ROOT / "src" / "reefkit_launcher" / "ui" / "controller.py").read_text(encoding="utf-8")
    body = source.split("    def rollback(self, app_id: str) -> None:", 1)[1].split("\n    def ", 1)[0]
    assert "self.runner.start(" in body


# 9. The test launcher does not bypass the PowerShell execution policy.
def test_tester_bat_has_no_execution_policy_bypass():
    assert "Bypass" not in Path(ROOT / "Tester-ReefKit.bat").read_text(encoding="utf-8")
