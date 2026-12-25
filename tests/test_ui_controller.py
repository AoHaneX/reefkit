"""Controller and main window, offscreen, with a scripted transport: check -> install -> update -> rollback."""

import gc
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QTimer
from PySide6.QtGui import QIcon

from reefkit_launcher.core.detection import Probes
from reefkit_launcher.core.github import API
from reefkit_launcher.core.library import Status
from reefkit_launcher.core.remote_catalog import OFFICIAL_CATALOG_URL
from reefkit_launcher.core.storage import Settings
from reefkit_launcher.paths import AppPaths
from reefkit_launcher.ui import controller as controller_module
from reefkit_launcher.ui.controller import Controller
from reefkit_launcher.ui.navigation import Route
from tests.conftest import response, serve_release
from tests.test_installer import build_release

LATEST = f"{API}/repos/AoHaneX/Shrimp-it/releases/latest"
MANTA = f"{API}/repos/AoHaneX/manta-layers/releases/latest"


@pytest.fixture(autouse=True)
def cleanup_qt_objects(qapp):
    """Destroy unparented test widgets while QApplication is still alive on Windows."""

    yield
    gc.collect()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    qapp.processEvents()


def wait_until(predicate, timeout_ms=10000) -> None:
    loop = QEventLoop()
    elapsed = 0
    while not predicate() and elapsed < timeout_ms:
        QTimer.singleShot(20, loop.quit)
        loop.exec()
        elapsed += 20
    assert predicate(), "condition not reached in time"


@pytest.fixture
def ctl(qapp, tmp_path, transport, monkeypatch):
    monkeypatch.setattr(controller_module.windows, "get_run_entry", lambda name: None)
    probes = Probes(uninstall_entries=lambda a, k: [], file_version=lambda p: None, expand=lambda p: "Z:/none")
    paths = AppPaths(tmp_path / "home")
    paths.ensure()
    transport.routes[MANTA] = response(404, {"message": "Not Found"})
    controller = Controller(paths, Settings(), transport, probes)
    controller.installer.running = lambda folder: []
    controller.installer.downloader.sleep = lambda s: None
    yield controller
    controller.shutdown()
    controller.runner._graveyard.clear()
    controller.deleteLater()
    qapp.processEvents()


def publish(transport, version):
    payload, assets = build_release(version)
    serve_release(transport, payload, assets)
    transport.routes[LATEST] = response(200, payload)


def test_check_install_update_rollback_through_the_controller(ctl, transport):
    notifications = []
    ctl.notify.connect(lambda title, text: notifications.append(title))
    publish(transport, "1.1.0")
    ctl.check_updates(manual=True)
    wait_until(lambda: not ctl.checking)
    view = ctl.view("shrimpit")
    assert view.status is Status.NOT_INSTALLED and view.latest_version == "1.1.0"
    assert ctl.settings.last_check

    ctl.install("shrimpit")
    wait_until(lambda: ctl.view("shrimpit").task is None and "shrimpit" not in ctl._tasks)
    assert ctl.view("shrimpit").status is Status.UP_TO_DATE

    publish(transport, "1.2.0")
    ctl.check_updates(manual=False)
    wait_until(lambda: not ctl.checking)
    assert ctl.view("shrimpit").status is Status.UPDATE_AVAILABLE
    assert notifications == ["Mise à jour disponible"]
    ctl.check_updates(manual=False)
    wait_until(lambda: not ctl.checking)
    assert notifications == ["Mise à jour disponible"]  # never repeated for the same version

    ctl.install("shrimpit")
    wait_until(lambda: "shrimpit" not in ctl._tasks)
    view = ctl.view("shrimpit")
    assert view.installation.version == "1.2.0" and view.notes_unseen
    ctl.mark_notes_seen("shrimpit")
    assert not ctl.view("shrimpit").notes_unseen

    assert ctl.previous_version("shrimpit") == "1.1.0"
    ctl.rollback("shrimpit")  # runs in a worker
    wait_until(lambda: "shrimpit" not in ctl._tasks)
    assert ctl.view("shrimpit").installation.version == "1.1.0"


def test_state_survives_a_restart_and_works_offline(ctl, transport, tmp_path):
    publish(transport, "1.1.0")
    ctl.check_updates()
    wait_until(lambda: not ctl.checking)
    ctl.install("shrimpit")
    wait_until(lambda: "shrimpit" not in ctl._tasks)
    transport.routes.clear()  # offline from now on
    again = Controller(ctl.paths, Settings.load(ctl.paths.settings_file), transport, ctl.probes)
    view = again.view("shrimpit")
    assert view.installed and view.installation.version == "1.1.0"
    assert view.latest_version == "1.1.0" and view.release_from_cache
    again.check_updates()
    wait_until(lambda: not again.checking)
    assert again.offline and again.view("shrimpit").status is Status.UP_TO_DATE
    launched = []
    from reefkit_launcher.ui import controller as module

    module.launch, original = (lambda exe: launched.append(exe)), module.launch
    try:
        again.launch("shrimpit")
    finally:
        module.launch = original
    assert launched and Path(launched[0]).name == "ShrimpIt.exe"
    again.shutdown()


def test_auto_install_skips_running_apps(ctl, transport):
    publish(transport, "1.1.0")
    ctl.check_updates()
    wait_until(lambda: not ctl.checking)
    ctl.install("shrimpit")
    wait_until(lambda: "shrimpit" not in ctl._tasks)
    ctl.settings.install_updates_automatically = True
    ctl.installer.running = lambda folder: [Path(folder) / "ShrimpIt.exe"]
    notes = []
    ctl.notify.connect(lambda title, text: notes.append(title))
    publish(transport, "1.2.0")
    ctl.check_updates(manual=False)
    wait_until(lambda: not ctl.checking)
    assert "Mise à jour reportée" in notes
    assert ctl.view("shrimpit").installation.version == "1.1.0"
    ctl.installer.running = lambda folder: []
    ctl.check_updates(manual=False)
    wait_until(lambda: not ctl.checking)
    wait_until(lambda: "shrimpit" not in ctl._tasks)
    assert ctl.view("shrimpit").installation.version == "1.2.0"


def test_cancel_a_download(ctl, transport):
    publish(transport, "1.1.0")
    ctl.check_updates()
    wait_until(lambda: not ctl.checking)
    ctl.installer.downloader.download = _cancel_aware_download(ctl)
    ctl.install("shrimpit")
    ctl.cancel("shrimpit")
    wait_until(lambda: "shrimpit" not in ctl._tasks)
    assert ctl.view("shrimpit").status is Status.NOT_INSTALLED and ctl.view("shrimpit").error is None


@pytest.mark.parametrize(
    "message",
    [
        "L'installeur demande des droits d'administrateur : installation annulée.",
        "Échec de l'installeur : installation annulée avant son début. Journal : setup.log",
    ],
)
def test_installer_failures_mentioning_cancel_are_reported_as_errors(ctl, message):
    from reefkit_launcher.core.installer import InstallError

    messages = []
    ctl.message.connect(lambda level, text: messages.append((level, text)))
    ctl._on_install_failed("shrimpit", InstallError(message))
    assert ctl.view("shrimpit").error == message
    assert messages and messages[-1][0] == "error"


def test_install_cancelled_is_silent(ctl):
    from reefkit_launcher.core.installer import InstallCancelled

    messages = []
    ctl.message.connect(lambda level, text: messages.append((level, text)))
    ctl._on_install_failed("shrimpit", InstallCancelled())
    assert ctl.view("shrimpit").error is None
    assert messages == [("info", "Shrimp'It : opération annulée.")]


def test_automatic_update_of_an_app_opened_meanwhile_shows_no_dialog(ctl):
    from reefkit_launcher.core.installer import AppRunning

    conflicts = []
    ctl.running_conflict.connect(conflicts.append)
    ctl._on_install_failed("shrimpit", AppRunning([Path("C:/Apps/ShrimpIt.exe")]), automatic=True)
    assert conflicts == [] and ctl.view("shrimpit").task is None
    ctl._on_install_failed("shrimpit", AppRunning([Path("C:/Apps/ShrimpIt.exe")]))
    assert conflicts == ["shrimpit"]  # a click on « Mettre à jour » still explains why


def test_a_failed_settings_write_never_leaves_the_check_spinning(ctl, transport, monkeypatch):
    publish(transport, "1.1.0")
    messages = []
    ctl.message.connect(lambda level, text: messages.append(level))

    def locked(self, path):
        raise PermissionError("settings.json locked")

    monkeypatch.setattr(Settings, "save", locked)
    ctl.check_updates(manual=True)
    wait_until(lambda: not ctl.checking)
    assert "error" in messages and ctl.view("shrimpit").resolved is not None


def _cancel_aware_download(ctl):
    import time

    from reefkit_launcher.core.downloader import DownloadCancelled

    def download(request, progress=None, cancelled=lambda: False):
        for _ in range(500):
            if cancelled():
                raise DownloadCancelled("annulé")
            time.sleep(0.01)
        raise AssertionError("never cancelled")

    return download


def test_main_window_navigation(ctl, transport):
    from reefkit_launcher.ui.main_window import MainWindow

    window = MainWindow(ctl, QIcon())
    window.show()
    assert window.stack.currentWidget() is window.library
    assert set(window.library.tiles) == {
        "shrimpit",
        "manta-layers",
        "narwhave",
        "squidlink",
        "coralpick",
        "octotap",
        "jellytimer",
        "future-app",
    }
    window.library.open_app.emit("shrimpit")
    assert window.stack.currentWidget() is window.app_page and window.app_page.app_id == "shrimpit"
    window.sidebar.settings.click()
    assert window.stack.currentWidget() is window.settings_page
    window.back()
    assert window.app_page.app_id == "shrimpit" and window.sidebar.app_buttons["shrimpit"].isChecked()
    window.back()
    assert window.stack.currentWidget() is window.library and not window.sidebar.back_button.isEnabled()
    window.forward()
    assert window.stack.currentWidget() is window.app_page
    window.go(Route.app("unknown"))
    assert window.stack.currentWidget() is window.library
    window.library.search.setText("zzz")
    assert window.library.content.currentWidget() is window.library.empty_page
    window._quitting = True
    window.hide()
    window.deleteLater()


def test_install_waits_for_the_cache_cleaning(ctl, transport):
    publish(transport, "1.1.0")
    ctl.check_updates()
    wait_until(lambda: not ctl.checking)
    messages = []
    ctl.message.connect(lambda level, text: messages.append((level, text)))
    ctl._cleaning = True
    ctl.install("shrimpit")
    assert "shrimpit" not in ctl._tasks and ctl.view("shrimpit").task is None
    assert messages[-1][0] == "error" and ctl.busy()
    ctl._cleaning = False
    ctl.clean_cache()
    assert ctl._cleaning
    wait_until(lambda: not ctl._cleaning)
    assert messages[-1][0] == "info" and not ctl.busy()


def test_quitting_is_refused_during_the_install_stage(ctl, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from reefkit_launcher.core.library import TaskState
    from reefkit_launcher.ui.main_window import MainWindow

    shown = []
    monkeypatch.setattr(QMessageBox, "information", lambda *args: shown.append(args[2]))
    window = MainWindow(ctl, QIcon())
    window.show()
    ctl._set(ctl.view("shrimpit").with_(task=TaskState("install")))
    assert ctl.installing() == ["Shrimp'It"]
    window.quit()
    assert window.isVisible() and shown and "Shrimp'It" in shown[0]
    ctl._set(ctl.view("shrimpit").with_(task=None))
    assert ctl.installing() == []
    window._quitting = True
    window.hide()
    window.deleteLater()


def test_rollback_is_not_undone_by_the_automatic_install(ctl, transport):
    publish(transport, "1.1.0")
    ctl.check_updates(manual=False)
    wait_until(lambda: not ctl.checking)
    ctl.install("shrimpit")
    wait_until(lambda: "shrimpit" not in ctl._tasks)
    publish(transport, "1.2.0")
    ctl.check_updates(manual=False)
    wait_until(lambda: not ctl.checking)
    ctl.install("shrimpit")
    wait_until(lambda: "shrimpit" not in ctl._tasks)
    ctl.rollback("shrimpit")
    wait_until(lambda: "shrimpit" not in ctl._tasks)
    assert ctl.view("shrimpit").postponed_version == "1.2.0"

    ctl.settings.install_updates_automatically = True
    ctl.check_updates(manual=False)
    wait_until(lambda: not ctl.checking)
    wait_until(lambda: "shrimpit" not in ctl._tasks)
    assert ctl.view("shrimpit").installation.version == "1.1.0"  # the restored version stays

    publish(transport, "1.3.0")  # a newer release is installed as usual
    ctl.check_updates(manual=False)
    wait_until(lambda: not ctl.checking)
    wait_until(lambda: "shrimpit" not in ctl._tasks)
    assert ctl.view("shrimpit").installation.version == "1.3.0"


def test_retry_runs_the_last_requested_install(ctl, transport, monkeypatch):
    payload, _assets = build_release("1.1.0")
    transport.routes[LATEST] = response(200, payload)
    for item in payload["assets"]:
        transport.routes[item["browser_download_url"]] = response(404)
    ctl.check_updates(manual=False)
    wait_until(lambda: not ctl.checking)
    ctl._last_action["shrimpit"] = "dev"  # an earlier test-build attempt failed
    ctl.install("shrimpit")  # then a public install fails too
    wait_until(lambda: "shrimpit" not in ctl._tasks)
    assert ctl.view("shrimpit").error

    calls = []
    monkeypatch.setattr(ctl, "install", lambda app_id, automatic=False: calls.append(("install", app_id)))
    monkeypatch.setattr(ctl, "install_dev", lambda app_id: calls.append(("install_dev", app_id)))
    ctl.retry("shrimpit")
    ctl.retry_after_conflict("shrimpit")
    assert calls == [("install", "shrimpit"), ("install", "shrimpit")]


# --- remote catalogue through the controller ---------------------------------------------------------------------


@pytest.fixture
def signed(monkeypatch):
    from reefkit_launcher.core import remote_catalog
    from tests import test_remote_catalog as remote

    monkeypatch.setattr(remote_catalog, "TRUSTED_KEYS", {"test": remote.PUBLIC.hex()})
    return remote


def check(ctl):
    ctl.check_updates(manual=True)
    wait_until(lambda: not ctl.checking)


def test_a_new_application_and_its_mascot_appear_without_restarting(ctl, transport, signed, catalog_data):
    from reefkit_launcher.ui import widgets

    mascot = signed.png()
    data = signed.remote_data(catalog_data, apps=[signed.NEW_APP], icons={"new-app.png": mascot})
    data["applications"] = [a for a in data["applications"] if a["id"] != "squidlink"]
    data["applications"] += [{**signed.NEW_APP, "id": "squidlink", "status": "in-development", "icon": "squidlink.png"}]
    signed.serve(transport, data, icons={"new-app.png": mascot})
    changes, views = [], []
    ctl.catalog_changed.connect(lambda: changes.append(1))
    ctl.views_changed.connect(lambda: views.append(1))
    assert ctl.view("new-app") is None and ctl.catalog.source == "bundled"
    check(ctl)
    assert ctl.catalog.source == "remote" and ctl.view("new-app").app.display_name == "New App"
    assert changes and views and ctl.settings.catalog_last_refresh and ctl.catalog_error is None
    assert widgets._icon_image("new-app.png") is not None  # its own mascot, never invented
    assert widgets._icon_image("never-published.png") is None  # monogram territory


def test_an_application_can_go_from_planned_to_available_without_a_launcher_release(
    ctl, transport, signed, catalog_data
):
    assert ctl.view("future-app").status is Status.PLANNED
    squid = next(a for a in catalog_data["applications"] if a["id"] == "squidlink")
    data = signed.remote_data(catalog_data)
    next(a for a in data["applications"] if a["id"] == "squidlink").update(status="available", availableVersion="0.1.0")
    signed.serve(transport, data)
    assert ctl.view("squidlink").status is Status.IN_DEVELOPMENT and squid["status"] == "in-development"
    check(ctl)
    assert ctl.catalog.get("squidlink").status.value == "available"
    assert ctl.view("squidlink").status is not Status.IN_DEVELOPMENT


def test_an_installed_application_dropped_by_the_catalogue_stays_and_keeps_its_data(
    ctl, transport, signed, catalog_data
):
    publish(transport, "1.1.0")
    check(ctl)
    ctl.install("shrimpit")
    wait_until(lambda: "shrimpit" not in ctl._tasks)
    folder = ctl.view("shrimpit").installation.directory
    data = signed.remote_data(catalog_data)
    data["applications"] = [a for a in data["applications"] if a["id"] != "shrimpit"]
    signed.serve(transport, data)
    check(ctl)
    assert ctl.catalog.source == "remote" and ctl.view("shrimpit").installed and folder.is_dir()
    assert ctl.view("shrimpit").app.id in {app.id for app in ctl.apps()}  # still in the library
    ctl.set_official_catalog(False)  # back to the bundled copy: nothing disappears either
    assert ctl.view("shrimpit").installed


def test_an_application_not_installed_disappears_with_the_catalogue(ctl, transport, signed, catalog_data):
    data = signed.remote_data(catalog_data)
    data["applications"] = [a for a in data["applications"] if a["id"] != "narwhave"]
    signed.serve(transport, data)
    check(ctl)
    assert ctl.view("narwhave") is None


def test_turning_the_official_catalogue_off_goes_back_to_the_bundled_one_at_once(ctl, transport, signed, catalog_data):
    from reefkit_launcher.ui import widgets

    mascot = signed.png()
    signed.serve(
        transport,
        signed.remote_data(catalog_data, apps=[signed.NEW_APP], icons={"new-app.png": mascot}),
        icons={"new-app.png": mascot},
    )
    check(ctl)
    assert ctl.view("new-app") is not None
    calls = len(transport.calls)
    ctl.set_official_catalog(False)
    assert ctl.view("new-app") is None and ctl.catalog.source == "bundled"
    assert widgets._icon_image("new-app.png") is None
    assert Settings.load(ctl.paths.settings_file).official_catalog is False
    assert len(transport.calls) == calls  # nothing fetched while it is off
    check(ctl)
    assert ctl.catalog.source == "bundled" and not any(u == OFFICIAL_CATALOG_URL for u, _ in transport.calls[calls:])
    ctl.set_official_catalog(True)
    wait_until(lambda: not ctl.checking)
    assert ctl.view("new-app") is not None


def test_a_forged_catalogue_changes_nothing_and_the_installed_apps_keep_working(ctl, transport, signed, catalog_data):
    data = signed.remote_data(catalog_data, apps=[signed.NEW_APP])
    signed.serve(transport, data, sig=signed.signature_file(b"something else"))
    messages = []
    ctl.message.connect(lambda level, text: messages.append((level, text)))
    publish(transport, "1.1.0")
    check(ctl)
    assert ctl.catalog.source == "bundled" and ctl.view("new-app") is None
    assert "signature" in ctl.catalog_error and not ctl.settings.catalog_last_refresh
    assert ctl.view("shrimpit").latest_version == "1.1.0"  # the rest of the check went through
    ctl.install("shrimpit")
    wait_until(lambda: "shrimpit" not in ctl._tasks)
    assert ctl.view("shrimpit").installed


def test_the_catalogue_survives_a_restart_and_works_offline(ctl, transport, signed, catalog_data):
    signed.serve(transport, signed.remote_data(catalog_data, apps=[signed.NEW_APP]))
    check(ctl)
    transport.routes.clear()
    again = Controller(ctl.paths, Settings.load(ctl.paths.settings_file), transport, ctl.probes)
    assert again.catalog.source == "cache" and again.view("new-app") is not None
    again.check_updates()
    wait_until(lambda: not again.checking)
    assert again.catalog.source == "cache" and again.view("new-app") is not None and again.catalog_error
    again.shutdown()


def test_a_custom_catalogue_address_replaces_the_official_one(ctl, transport, signed, catalog_data):
    url = "https://raw.githubusercontent.com/AoHaneX/other/main/catalog.json"
    data = signed.remote_data(catalog_data, apps=[signed.NEW_APP])
    signed.serve(transport, data, url=url)
    ctl.set_remote_catalog(url)
    wait_until(lambda: not ctl.checking)
    assert ctl.catalog.source == "remote" and ctl.view("new-app") is not None
    assert OFFICIAL_CATALOG_URL not in [u for u, _ in transport.calls]
    ctl.set_remote_catalog("")
    assert ctl.view("new-app") is None


def test_library_sidebar_and_page_follow_the_catalogue_without_restarting(ctl, transport, signed, catalog_data):
    from reefkit_launcher.ui.main_window import MainWindow

    window = MainWindow(ctl, QIcon())
    window.show()
    window.go(Route.app("narwhave"))
    assert "new-app" not in window.library.tiles and "new-app" not in window.sidebar.app_items
    mascot = signed.png()
    data = signed.remote_data(catalog_data, apps=[signed.NEW_APP], icons={"new-app.png": mascot})
    data["applications"] = [a for a in data["applications"] if a["id"] != "narwhave"]
    signed.serve(transport, data, icons={"new-app.png": mascot})
    check(ctl)
    assert "new-app" in window.library.tiles and "new-app" in window.sidebar.app_items
    assert "narwhave" not in window.library.tiles and "narwhave" not in window.sidebar.app_items
    assert window.stack.currentWidget() is window.library  # the page of a removed application is left
    ctl.set_official_catalog(False)
    assert "new-app" not in window.library.tiles and "narwhave" in window.sidebar.app_items
    window.close()
