"""Repair: compare an installed version with its official package, replace only what is damaged, lose nothing."""

import _winapi
import shutil
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from reefkit_launcher.core import archive, installer
from reefkit_launcher.core.downloader import DownloadError
from reefkit_launcher.core.github import API
from reefkit_launcher.core.installer import InstallError, RepairResult
from reefkit_launcher.core.library import TaskState
from reefkit_launcher.core.storage import InstallRecord
from tests.conftest import make_zip, response, serve_release
from tests.test_favorites import install_fake
from tests.test_installer import REPO, Env, build_release
from tests.test_ui_controller import wait_until


@pytest.fixture
def env(tmp_path, transport, catalog):
    return Env(tmp_path, transport, catalog)


def install(env, version="1.1.0", **kwargs):
    env.manager.install_portable(env.app, env.publish(version, **kwargs), None)
    return env.current()


def test_a_healthy_installation_is_compared_and_left_exactly_as_it_is(env):
    current = install(env)
    marker = Path(current.directory, "ShrimpIt.exe").stat().st_mtime_ns
    stages = []
    result = env.manager.repair(env.app, current, env.publish("1.1.0"), lambda p: stages.append(p.stage))
    assert result == RepairResult("1.1.0", "files", compared=2)  # the exe and the library
    assert "compare" in stages and not result.repaired
    assert Path(current.directory, "ShrimpIt.exe").stat().st_mtime_ns == marker  # nothing was replaced
    assert not list((env.tmp / "Downloads").iterdir())
    assert "conformes" in result.describe("Shrimp'It")


def test_a_damaged_or_missing_file_is_replaced_and_what_lives_outside_the_version_folder_is_not_touched(env):
    current = install(env)
    data = env.tmp / "UserData" / "settings.json"  # convention 1: user data never lives under Apps\
    data.parent.mkdir()
    data.write_text("mine")
    Path(current.directory, "_internal", "lib.dll").write_bytes(b"corrupted")
    Path(current.directory, "ShrimpIt.exe").unlink()
    result = env.manager.repair(env.app, current, env.publish("1.1.0"))
    assert result.repaired and (result.compared, result.damaged) == (2, 2)
    assert "2 fichier(s) sur 2" in result.describe("Shrimp'It")
    fixed = env.current()
    assert fixed.version == "1.1.0" and Path(fixed.executable).read_bytes() == b"MZ-app"
    assert Path(fixed.directory, "_internal", "lib.dll").read_bytes() == b"dll"
    assert data.read_text() == "mine"
    versions_folder = env.tmp / "Apps" / "shrimpit" / "versions"
    assert [p.name for p in versions_folder.iterdir()] == ["1.1.0"]  # no ".old-" folder, no staging left
    assert not list((env.tmp / "Apps" / "shrimpit").glob(".staging-*")) and not list((env.tmp / "Downloads").iterdir())


def test_files_the_user_added_to_the_version_folder_survive_a_repair(env):
    current = install(env)
    Path(current.directory, "config.ini").write_text("mine")
    Path(current.directory, "plugins").mkdir()
    Path(current.directory, "plugins", "extra.dll").write_bytes(b"extra")
    Path(current.directory, "_internal", "lib.dll").write_bytes(b"corrupted")
    result = env.manager.repair(env.app, current, env.publish("1.1.0"))
    assert result.repaired
    fixed = Path(env.current().directory)
    assert (fixed / "_internal" / "lib.dll").read_bytes() == b"dll"  # the official file wins
    assert (fixed / "config.ini").read_text() == "mine"
    assert (fixed / "plugins" / "extra.dll").read_bytes() == b"extra"
    assert [p.name for p in fixed.parent.iterdir()] == ["1.1.0"]


def test_a_folder_the_user_made_where_the_package_has_a_file_does_not_block_the_repair(env):
    current = install(env)
    Path(current.directory, "ShrimpIt.exe").unlink()
    Path(current.directory, "ShrimpIt.exe").mkdir()  # a folder named like the official executable
    Path(current.directory, "ShrimpIt.exe", "notes.txt").write_text("mine")
    Path(current.directory, "config.ini").write_text("mine")
    result = env.manager.repair(env.app, current, env.publish("1.1.0"))
    assert result.repaired
    fixed = Path(env.current().directory)
    assert (fixed / "ShrimpIt.exe").read_bytes() == b"MZ-app"  # the official file wins
    assert (fixed / "config.ini").read_text() == "mine"  # the rest of the user's files is still carried over


def test_a_file_the_user_made_where_the_package_has_a_folder_does_not_block_the_repair(env):
    current = install(env)
    shutil.rmtree(Path(current.directory, "_internal"))
    Path(current.directory, "_internal").write_text("not a folder")
    result = env.manager.repair(env.app, current, env.publish("1.1.0"))
    assert result.repaired
    assert Path(env.current().directory, "_internal", "lib.dll").read_bytes() == b"dll"


def refuse(*args, **kwargs):
    raise PermissionError("denied")


def test_a_user_file_is_copied_when_a_link_is_not_possible(env, monkeypatch):
    current = install(env)
    Path(current.directory, "config.ini").write_text("mine")
    Path(current.directory, "_internal", "lib.dll").write_bytes(b"corrupted")
    monkeypatch.setattr(installer.os, "link", refuse)
    assert env.manager.repair(env.app, current, env.publish("1.1.0")).repaired
    assert Path(env.current().directory, "config.ini").read_text() == "mine"


def test_a_user_file_that_cannot_be_carried_over_stops_the_repair_before_anything_moves(env, monkeypatch):
    current = install(env)
    Path(current.directory, "config.ini").write_text("mine")
    Path(current.directory, "_internal", "lib.dll").write_bytes(b"corrupted")
    monkeypatch.setattr(installer.os, "link", refuse)
    monkeypatch.setattr(installer.shutil, "copy2", refuse)
    with pytest.raises(InstallError, match="Rien n'a été modifié"):
        env.manager.repair(env.app, current, env.publish("1.1.0"))
    assert Path(current.directory, "_internal", "lib.dll").read_bytes() == b"corrupted"  # left as it was
    assert Path(current.directory, "config.ini").read_text() == "mine"
    assert [p.name for p in Path(current.directory).parent.iterdir()] == ["1.1.0"]
    assert not list((env.tmp / "Apps" / "shrimpit").glob(".staging-*"))


def test_the_previous_version_stays_restorable_after_a_repair(env):
    install(env, "1.1.0")
    env.manager.install_portable(env.app, env.publish("1.2.0"), env.current())
    current = env.current()
    Path(current.directory, "_internal", "lib.dll").write_bytes(b"bad")
    env.manager.repair(env.app, current, env.publish("1.2.0"))
    record = env.state.record("shrimpit")
    assert record.version == "1.2.0" and record.previous.version == "1.1.0"
    assert Path(record.previous.directory, "ShrimpIt.exe").is_file()


def test_a_package_that_fails_verification_changes_nothing(env):
    current = install(env)
    Path(current.directory, "_internal", "lib.dll").write_bytes(b"bad")
    resolved = env.publish("1.1.0")
    url = f"https://github.com/{REPO}/releases/download/v1.1.0/ShrimpIt-v1.1.0-win64.zip"
    env.transport.routes[url] = response(200, make_zip({"ShrimpIt.exe": b"evil"}))
    with pytest.raises(DownloadError):
        env.manager.repair(env.app, current, resolved)
    assert Path(current.directory, "_internal", "lib.dll").read_bytes() == b"bad"  # left as it was, not half-fixed
    assert Path(current.directory, "ShrimpIt.exe").read_bytes() == b"MZ-app"
    assert not [p for p in (env.tmp / "Downloads").iterdir() if p.suffix != ".part"]  # a partial file is resumable


def test_only_a_copy_reefkit_manages_on_the_public_channel_in_its_own_folder_is_repaired(env):
    current = install(env)
    resolved = env.publish("1.1.0")
    for refused in (
        replace(current, kind="manual"),
        replace(current, kind="detected"),
        replace(current, channel="development"),
        replace(current, directory=env.tmp / "Elsewhere"),  # a portable record pointing outside Apps\<id>\versions
    ):
        with pytest.raises(InstallError):
            env.manager.repair(env.app, refused, resolved)
    with pytest.raises(InstallError):  # another version than the installed one is an update, not a repair
        env.manager.repair(env.app, current, env.publish("1.2.0"))
    assert (env.tmp / "Apps" / "shrimpit" / "versions" / "1.1.0" / "ShrimpIt.exe").is_file()


def test_an_open_application_is_never_repaired(env):
    current = install(env)
    env.running[current.directory] = [current.executable]
    with pytest.raises(InstallError):
        env.manager.repair(env.app, current, env.publish("1.1.0"))
    assert not list((env.tmp / "Downloads").iterdir())  # not even downloaded


def test_an_inno_setup_copy_gets_its_official_installer_back_and_the_result_says_so(env):
    env.manager.install_with_installer(env.app, env.publish("1.2.0"), None)
    found = env.current()
    assert found.kind == "installer"
    result = env.manager.repair(env.app, found, env.publish("1.2.0"))
    assert result.method == "installer" and result.compared == 0 and len(env.commands) == 2
    assert "non comparés un à un" in result.describe("Shrimp'It")


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are a Windows feature")
def test_the_comparison_never_follows_a_junction_out_of_the_installed_folder(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "lib.dll").write_bytes(b"dll")  # identical to the package, but not inside the folder
    folder = tmp_path / "version"
    folder.mkdir()
    (folder / "app.exe").write_bytes(b"MZ")
    _winapi.CreateJunction(str(outside), str(folder / "_internal"))
    package = tmp_path / "p.zip"
    package.write_bytes(make_zip({"app.exe": b"MZ", "_internal/lib.dll": b"dll"}))
    compared, different = archive.differences(package, folder)
    assert compared == 2 and different == ["_internal/lib.dll"]


# --- through the controller ---------------------------------------------------------------------------------------


def history(transport, *versions_served):
    payloads = []
    for version in versions_served:
        payload, assets = build_release(version)
        serve_release(transport, payload, assets)
        payloads.append(payload)
    transport.routes[f"{API}/repos/{REPO}/releases?per_page=100"] = response(200, payloads)


def test_the_menu_offers_repair_only_for_a_copy_reefkit_manages(launcher):
    ctl = launcher()
    assert not ctl.can_repair("shrimpit")  # not installed, nothing recorded
    install_fake(ctl, "shrimpit", "ShrimpIt.exe", "1.1.0")
    assert ctl.can_repair("shrimpit")
    ctl.state.set_record("octotap", None)
    assert not ctl.can_repair("octotap") and not ctl.can_repair("not-an-app")
    exe = ctl.repair_target("shrimpit").executable
    ctl.state.set_record("shrimpit", InstallRecord("manual", str(exe), "1.1.0", str(exe.parent)))
    ctl.rebuild_views()
    assert not ctl.can_repair("shrimpit")  # chosen by hand: ReefKit does not manage it


def test_repairing_through_the_controller_restores_a_copy_whose_executable_vanished(launcher, transport):
    ctl = launcher()
    exe = install_fake(ctl, "shrimpit", "ShrimpIt.exe", "1.1.0")
    exe.unlink()  # damaged: detection no longer finds it, the record still says what was installed
    ctl.rebuild_views()
    assert ctl.view("shrimpit").installation is None and ctl.can_repair("shrimpit")
    history(transport, "1.1.0", "1.2.0")
    messages = []
    ctl.message.connect(lambda level, text: messages.append((level, text)))
    ctl.repair("shrimpit")
    assert ctl.view("shrimpit").task == TaskState("verify") and ctl.busy()
    wait_until(lambda: not ctl.busy())
    assert ctl.view("shrimpit").installed and ctl.view("shrimpit").installation.version == "1.1.0"
    assert ctl.view("shrimpit").installation.executable.read_bytes() == b"MZ-app"
    assert messages and messages[-1][0] == "info" and "réparée" in messages[-1][1]


def test_a_version_that_is_gone_is_reported_and_nothing_else_is_installed(launcher, transport):
    ctl = launcher()
    folder = install_fake(ctl, "shrimpit", "ShrimpIt.exe", "1.0.0").parent
    history(transport, "1.2.0")  # 1.0.0 was removed from GitHub
    asked = []
    ctl.repair_unavailable.connect(lambda app_id, version: asked.append((app_id, version)))
    ctl.repair("shrimpit")
    wait_until(lambda: not ctl.busy())
    assert asked == [("shrimpit", "1.0.0")]
    assert ctl.view("shrimpit").installation.version == "1.0.0" and (folder / "ShrimpIt.exe").is_file()
    assert not (folder.parent / "1.2.0").exists()  # the newer one is only offered by the window, never installed


def test_a_release_without_any_way_to_verify_it_is_treated_as_gone(launcher, transport):
    ctl = launcher()
    install_fake(ctl, "shrimpit", "ShrimpIt.exe", "1.1.0")
    payload, assets = build_release("1.1.0", checksums=False)
    for asset in payload["assets"]:
        asset["digest"] = None
    serve_release(transport, payload, assets)
    transport.routes[f"{API}/repos/{REPO}/releases?per_page=100"] = response(200, [payload])
    asked = []
    ctl.repair_unavailable.connect(lambda app_id, version: asked.append(version))
    ctl.repair("shrimpit")
    wait_until(lambda: not ctl.busy())
    assert asked == ["1.1.0"]
