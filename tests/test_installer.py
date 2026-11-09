"""Install, update, failure and rollback of portable apps, plus the Inno Setup path — all offline."""

import subprocess
from pathlib import Path

import pytest

from reefkit_launcher.core.detection import Installation, Probes, detect
from reefkit_launcher.core.downloader import DownloadError, IntegrityError
from reefkit_launcher.core.github import parse_release
from reefkit_launcher.core.installer import AppBusy, AppRunning, InstallCancelled, InstallError, InstallManager
from reefkit_launcher.core.resolver import resolve
from reefkit_launcher.core.storage import StateStore
from tests.conftest import make_zip, release_payload, response, serve_release, sha

REPO = "AoHaneX/Shrimp-it"


def build_release(
    version: str, exe: bytes = b"MZ-app", extra: dict | None = None, checksums: bool = True, tamper_sums: bool = False
):
    portable = make_zip({"ShrimpIt.exe": exe, "_internal/lib.dll": b"dll", **(extra or {})})
    setup = b"MZ-setup-" + version.encode()
    assets = {f"ShrimpIt-v{version}-win64.zip": portable, f"ShrimpIt-v{version}-setup.exe": setup}
    if checksums:
        lines = "".join(f"{('0' * 64) if tamper_sums else sha(data)}  {name}\n" for name, data in assets.items())
        assets["SHA256SUMS.txt"] = lines.encode()
    return release_payload(REPO, version, assets), assets


class Env:
    def __init__(self, tmp_path, transport, catalog) -> None:
        self.tmp = tmp_path
        self.transport = transport
        self.app = catalog.get("shrimpit")
        self.state = StateStore(tmp_path / "state.json")
        self.running: dict[Path, list[Path]] = {}
        self.registry: dict[str, dict] = {}
        self.commands: list[list[str]] = []
        self.exit_code = 0
        probes = Probes(
            uninstall_entries=lambda app_id, key: [self.registry[app_id]] if app_id in self.registry else [],
            file_version=lambda path: None,
            expand=lambda path: str(tmp_path / "nowhere"),
        )
        self.probes = probes
        self.manager = InstallManager(
            tmp_path / "Apps",
            tmp_path / "Downloads",
            tmp_path / "Logs",
            transport,
            self.state,
            probes,
            running=lambda folder: self.running.get(Path(folder), []),
            run_process=self.run_setup,
        )
        self.manager.downloader.sleep = lambda _seconds: None

    def run_setup(self, command, timeout, check):
        self.commands.append(command)
        if self.exit_code == 0:
            folder = self.tmp / "Programs" / "Shrimpit"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "ShrimpIt.exe").write_bytes(b"MZ")
            self.registry[self.app.installer.app_id] = {"InstallLocation": str(folder), "DisplayVersion": "1.2.0"}
        return subprocess.CompletedProcess(command, self.exit_code)

    def publish(self, version: str, **kwargs):
        payload, assets = build_release(version, **kwargs)
        serve_release(self.transport, payload, assets)
        return resolve(self.app, parse_release(payload, REPO))

    def current(self) -> Installation | None:
        return detect(self.app, self.state.record(self.app.id), self.probes)


@pytest.fixture
def env(tmp_path, transport, catalog):
    return Env(tmp_path, transport, catalog)


def test_portable_install_then_update_keeps_previous(env):
    stages = []
    record = env.manager.install_portable(env.app, env.publish("1.1.0"), None, lambda p: stages.append(p.stage))
    assert record.version == "1.1.0" and Path(record.executable).read_bytes() == b"MZ-app"
    assert {"verify", "download", "extract", "install", "done"} <= set(stages)
    installed = env.current()
    assert installed.kind == "portable" and installed.version == "1.1.0"

    updated = env.manager.install_portable(env.app, env.publish("1.2.0", exe=b"MZ-new"), installed)
    assert updated.version == "1.2.0" and updated.previous.version == "1.1.0"
    assert Path(updated.previous.directory, "ShrimpIt.exe").read_bytes() == b"MZ-app"
    assert not list((env.tmp / "Downloads").iterdir())  # package removed after install
    assert not list((env.tmp / "Apps" / "shrimpit").glob(".staging-*"))


def test_only_current_and_previous_versions_are_kept(env):
    current = None
    for version in ("1.1.0", "1.2.0", "1.3.0"):
        env.manager.install_portable(env.app, env.publish(version), current)
        current = env.current()
    kept = sorted(p.name for p in (env.tmp / "Apps" / "shrimpit" / "versions").iterdir())
    assert kept == ["1.2.0", "1.3.0"]


def test_failed_update_keeps_the_working_version(env):
    env.manager.install_portable(env.app, env.publish("1.1.0"), None)
    before = env.current()
    broken = env.publish("1.2.0")  # served, then the archive is swapped for a truncated/foreign one
    bad_zip = make_zip({"Other.exe": b"MZ"})
    url = f"https://github.com/{REPO}/releases/download/v1.2.0/ShrimpIt-v1.2.0-win64.zip"
    env.transport.routes[url] = response(200, bad_zip)
    with pytest.raises(DownloadError):  # size and SHA-256 describe the real file
        env.manager.install_portable(env.app, broken, before)
    after = env.current()
    assert after.version == "1.1.0" and after.executable == before.executable
    assert not (env.tmp / "Apps" / "shrimpit" / "versions" / "1.2.0").exists()


def test_archive_without_the_expected_exe_is_refused(env):
    payload, assets = build_release("1.1.0")
    assets["ShrimpIt-v1.1.0-win64.zip"] = make_zip({"Wrong.exe": b"MZ"})
    del assets["SHA256SUMS.txt"]
    payload = release_payload(REPO, "1.1.0", assets)  # GitHub digests match the wrong archive
    serve_release(env.transport, payload, assets)
    resolved = resolve(env.app, parse_release(payload, REPO))
    with pytest.raises(InstallError, match="introuvable"):
        env.manager.install_portable(env.app, resolved, None)
    assert env.current() is None
    assert not (env.tmp / "Apps" / "shrimpit" / "versions" / "1.1.0").exists()


def test_contradicting_checksums_are_refused(env):
    with pytest.raises(IntegrityError, match="contradictoires"):
        env.manager.install_portable(env.app, env.publish("1.1.0", tamper_sums=True), None)


def test_missing_hashes_are_refused(env):
    payload, assets = build_release("1.1.0", checksums=False)
    payload = release_payload(REPO, "1.1.0", assets, digest=False)
    serve_release(env.transport, payload, assets)
    resolved = resolve(env.app, parse_release(payload, REPO))
    with pytest.raises(IntegrityError, match="Aucune empreinte"):
        env.manager.install_portable(env.app, resolved, None)


def test_dangerous_archive_is_refused(env):
    payload, assets = build_release("1.1.0", extra={"../../evil.exe": b"MZ"})
    serve_release(env.transport, payload, assets)
    resolved = resolve(env.app, parse_release(payload, REPO))
    with pytest.raises(InstallError, match="Archive refusée"):
        env.manager.install_portable(env.app, resolved, None)
    assert not (env.tmp / "Apps" / "evil.exe").exists()


def test_update_is_refused_while_the_app_runs(env):
    env.manager.install_portable(env.app, env.publish("1.1.0"), None)
    current = env.current()
    env.running[Path(current.directory)] = [current.executable]
    with pytest.raises(AppRunning):
        env.manager.install_portable(env.app, env.publish("1.2.0"), current)
    assert env.current().version == "1.1.0"


def test_rollback_swaps_current_and_previous(env):
    env.manager.install_portable(env.app, env.publish("1.1.0"), None)
    env.manager.install_portable(env.app, env.publish("1.2.0", exe=b"MZ-new"), env.current())
    restored = env.manager.rollback(env.app, env.current())
    assert restored.version == "1.1.0" and restored.previous.version == "1.2.0"
    assert Path(env.current().executable).read_bytes() == b"MZ-app"
    again = env.manager.rollback(env.app, env.current())
    assert again.version == "1.2.0"


def test_rollback_without_previous_version(env):
    env.manager.install_portable(env.app, env.publish("1.1.0"), None)
    with pytest.raises(InstallError, match="Aucune version précédente"):
        env.manager.rollback(env.app, env.current())


def test_concurrent_operations_on_one_app_are_refused(env):
    env.manager._acquire("shrimpit")
    with pytest.raises(AppBusy):
        env.manager.install_portable(env.app, env.publish("1.1.0"), None)


def test_user_data_outside_the_app_folder_is_untouched(env):
    data = env.tmp / "LocalAppData" / "BlueShrimp" / "Shrimpit" / "history.json"
    data.parent.mkdir(parents=True)
    data.write_text("precious", encoding="utf-8")
    env.manager.install_portable(env.app, env.publish("1.1.0"), None)
    env.manager.install_portable(env.app, env.publish("1.2.0"), env.current())
    env.manager.rollback(env.app, env.current())
    assert data.read_text(encoding="utf-8") == "precious"


def test_inno_setup_install_uses_catalogue_arguments(env):
    record = env.manager.install_with_installer(env.app, env.publish("1.2.0"), None)
    command = env.commands[0]
    assert command[0].endswith("ShrimpIt-v1.2.0-setup.exe")
    assert command[1:5] == ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER"]
    assert command[5].startswith("/LOG=")
    assert record.kind == "installer" and record.version == "1.2.0"
    assert env.current().kind == "installer"


def test_inno_setup_failure_reports_the_exit_code(env):
    env.exit_code = 5
    with pytest.raises(InstallError, match="annulée par l'utilisateur"):
        env.manager.install_with_installer(env.app, env.publish("1.2.0"), None)
    assert env.state.record("shrimpit") is None


@pytest.mark.parametrize("exit_code", [2, 5])
def test_inno_setup_exit_codes_are_failures_not_cancellations(env, exit_code):
    env.exit_code = exit_code
    with pytest.raises(InstallError) as caught:
        env.manager.install_with_installer(env.app, env.publish("1.2.0"), None)
    assert not isinstance(caught.value, InstallCancelled)


def test_installer_needing_elevation_is_a_failure_not_a_cancellation(env):
    def elevation_required(command, **_kwargs):
        error = OSError("The requested operation requires elevation")
        error.winerror = 740
        raise error

    env.manager.run_process = elevation_required
    with pytest.raises(InstallError, match="droits d'administrateur") as caught:
        env.manager.install_with_installer(env.app, env.publish("1.2.0"), None)
    assert not isinstance(caught.value, InstallCancelled)


def test_cancelled_extraction_raises_install_cancelled(env):
    calls = []

    def cancel_after_download() -> bool:
        calls.append(None)
        return any((env.tmp / "Downloads").glob("*.zip"))  # the package is there: extraction starts

    with pytest.raises(InstallCancelled):
        env.manager.install_portable(env.app, env.publish("1.1.0"), None, cancelled=cancel_after_download)
    assert env.current() is None and calls


def test_existing_installer_install_is_updated_with_the_installer(env):
    env.manager.install_with_installer(env.app, env.publish("1.2.0"), None)
    assert env.manager.choose_method(env.app, env.current()) == "installer"
    assert env.manager.choose_method(env.app, None) == "portable"


def test_reinstall_after_the_current_exe_vanished_keeps_the_previous_version(env):
    env.manager.install_portable(env.app, env.publish("1.1.0"), None)
    updated = env.manager.install_portable(env.app, env.publish("1.2.0"), env.current())
    Path(updated.executable).unlink()  # antivirus, manual deletion...
    assert env.current() is None
    reinstalled = env.manager.install_portable(env.app, env.publish("1.2.0"), None)
    assert reinstalled.previous is not None and reinstalled.previous.version == "1.1.0"
    kept = sorted(p.name for p in (env.tmp / "Apps" / "shrimpit" / "versions").iterdir())
    assert kept == ["1.1.0", "1.2.0"]
    assert env.manager.rollback(env.app, env.current()).version == "1.1.0"


def test_isolated_sandbox_never_runs_the_windows_installer(env):
    env.manager.install_with_installer(env.app, env.publish("1.2.0"), None)
    installed = env.current()
    assert env.manager.choose_method(env.app, installed) == "installer"
    env.probes.include_system = False
    assert env.manager.choose_method(env.app, installed) == "portable"
    with pytest.raises(InstallError, match="Bac à sable"):
        env.manager.install_with_installer(env.app, env.publish("1.3.0"), None)
    assert len(env.commands) == 1
