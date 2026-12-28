"""Application statuses and developer test builds, through the controller and the real widgets (offscreen).

Scenario numbers refer to the brief: 1 public user without gh, 3 no access, 4/7 access and install,
9 PLANNED -> IN_DEVELOPMENT -> AVAILABLE, 10 offline, 11 no secrets shipped, 12 public regression.
"""

from __future__ import annotations

import copy
import gc
import hashlib
import os
import re
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QTimer
from PySide6.QtGui import QColor

from reefkit_launcher.core.catalog import AppStatus, parse_catalog
from reefkit_launcher.core.detection import Probes, detect
from reefkit_launcher.core.devaccess import DeveloperAccess, GhCliProvider, parse_config
from reefkit_launcher.core.downloader import OWNER_MARKER
from reefkit_launcher.core.github import API, parse_release
from reefkit_launcher.core.http import NetworkError
from reefkit_launcher.core.library import AppView, Status, dev_build_action, primary_action
from reefkit_launcher.core.resolver import resolve
from reefkit_launcher.core.storage import DEVELOPMENT, InstallRecord, Settings, StateStore
from reefkit_launcher.paths import AppPaths, asset
from reefkit_launcher.ui import controller as controller_module
from reefkit_launcher.ui.controller import Controller
from reefkit_launcher.ui.widgets import app_pixmap
from tests.conftest import CATALOG_DATA, ROOT, response
from tests.fakegh import FakeGh, narwhave_zip, write_config

REPO = "AoHaneX/narwhave-tests"
MANTA = f"{API}/repos/AoHaneX/manta-layers/releases/latest"
CONFIG = {"narwhave": {"repository": REPO, "channel": "prerelease", "asset_pattern": "Narwhave-*-win64.zip"}}
ZIP_NAME = "Narwhave-v0.4.0-beta.1-win64.zip"
NO_SYSTEM = Probes(uninstall_entries=lambda a, k: [], file_version=lambda p: None, expand=lambda p: "Z:/none")


def wait_until(predicate, timeout_ms=10000) -> None:
    loop = QEventLoop()
    elapsed = 0
    while not predicate() and elapsed < timeout_ms:
        QTimer.singleShot(20, loop.quit)
        loop.exec()
        elapsed += 20
    assert predicate(), "condition not reached in time"


@pytest.fixture(autouse=True)
def cleanup_qt_objects(qapp):
    """Destroy unparented test widgets while QApplication is still alive on Windows."""

    yield
    gc.collect()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    qapp.processEvents()


def make_controller(tmp_path, transport, monkeypatch, developer=None) -> Controller:
    monkeypatch.setattr(controller_module.windows, "get_run_entry", lambda name: None)
    paths = AppPaths(tmp_path / "home")
    paths.ensure()
    transport.routes[MANTA] = response(404, {"message": "Not Found"})
    controller = Controller(paths, Settings(), transport, NO_SYSTEM, developer=developer)
    controller.installer.running = lambda folder: []
    controller.installer.downloader.sleep = lambda s: None
    return controller


def no_cli_provider() -> GhCliProvider:
    def forbidden(*args, **kwargs):
        raise AssertionError("GitHub CLI must not run for a public user")

    return GhCliProvider(which=lambda name: None, environ={}, run=forbidden, popen=forbidden)


@pytest.fixture
def public(qapp, tmp_path, transport, monkeypatch):
    home = tmp_path / "home"
    controller = make_controller(
        tmp_path, transport, monkeypatch, DeveloperAccess(no_cli_provider(), home / "developer.json", home / "dl")
    )
    yield controller
    controller.shutdown()
    controller.runner._graveyard.clear()
    controller.deleteLater()
    qapp.processEvents()


@pytest.fixture
def gh() -> FakeGh:
    return FakeGh()


@pytest.fixture
def dev(qapp, tmp_path, transport, monkeypatch, gh):
    home = tmp_path / "home"
    controller = make_controller(tmp_path, transport, monkeypatch, gh.access(home))
    yield controller
    controller.shutdown()
    controller.runner._graveyard.clear()
    controller.deleteLater()
    qapp.processEvents()


def pages(controller):
    from reefkit_launcher.ui.app_page import AppPage
    from reefkit_launcher.ui.library_page import LibraryPage
    from reefkit_launcher.ui.settings_page import SettingsPage

    return LibraryPage(controller), AppPage(controller), SettingsPage(controller)


def public_snapshot(app_page, app_id):
    """What a visitor sees on a details page."""
    app_page.show_app(app_id)
    return (
        app_page.primary.isVisibleTo(app_page),
        app_page.lifecycle.text(),
        app_page.dev_frame.isVisibleTo(app_page),
        app_page.status_chip.text(),
    )


# --- scenario 1 and 12: the public interface -------------------------------------------------------------------


def test_scenario_1_public_user_without_github_cli(public):
    public.start()
    wait_until(lambda: not public.checking, 5000)
    assert public.dev_snapshot is None  # no developer.json: GitHub CLI was never asked anything
    library, app_page, settings = pages(public)
    narwhave, planned, shrimpit = (public.view(i) for i in ("narwhave", "future-app", "shrimpit"))
    assert narwhave.status is Status.IN_DEVELOPMENT and primary_action(narwhave).key == "none"
    assert planned.status is Status.PLANNED and planned.greyed and not planned.app.published
    assert shrimpit.status is Status.NOT_INSTALLED and not shrimpit.greyed
    assert library.tiles["narwhave"].property("greyed") == "true"
    assert not library.tiles["narwhave"].test_chip.isVisibleTo(library.tiles["narwhave"])
    assert library.tiles["narwhave"].chip.text() == "En développement"
    assert library.tiles["future-app"].chip.text() == "À venir"
    visible, lifecycle, dev_panel, chip = public_snapshot(app_page, "future-app")
    assert not visible and "prévue" in lifecycle and not dev_panel and chip == "À venir"
    assert not app_page.notes_frame.isVisibleTo(app_page)
    assert app_page.manage_button.isVisibleTo(app_page)  # « Thème de la mascotte » is always there
    assert not app_page.pick_exe.isVisibleTo(app_page)  # no executable known for a planned app
    _, lifecycle, _, _ = public_snapshot(app_page, "narwhave")
    assert "en cours de développement" in lifecycle
    assert "non installé" in settings.gh_state.text()


def test_scenario_12_available_apps_are_unchanged(public, transport):
    library, app_page, _ = pages(public)
    visible, lifecycle, dev_panel, _ = public_snapshot(app_page, "shrimpit")
    assert visible and lifecycle == "" and not dev_panel
    assert app_page.notes_frame.isVisibleTo(app_page) and app_page.manage_button.isVisibleTo(app_page)
    assert library.tiles["shrimpit"].property("greyed") == "false"
    # Only available applications are checked on GitHub: no request for narwhave or future-app.
    public.check_updates(manual=True)
    wait_until(lambda: not public.checking)
    urls = {url for url, _ in transport.calls}
    assert not any("narwhave" in url or "future-app" in url for url in urls)


# --- scenarios 3, 4 and 7 through the window ----------------------------------------------------------------


def publish_test_build(gh: FakeGh) -> bytes:
    data = narwhave_zip()
    gh.release(REPO, "v0.4.0-beta.1", {ZIP_NAME: data})
    return data


def refresh(controller):
    controller.refresh_developer()
    wait_until(lambda: not controller.dev_refreshing)


def test_scenario_3_without_access_the_interface_stays_public(dev, public, gh, tmp_path):
    write_config(tmp_path / "home", CONFIG)  # configured, but this account cannot read the repository
    refresh(dev)
    assert dev.dev_snapshot.session.signed_in and dev.dev_snapshot.apps["narwhave"].access == "denied"
    assert dev.view("narwhave").dev is None
    _, dev_page, dev_settings = pages(dev)
    _, public_page, _ = pages(public)
    assert public_snapshot(dev_page, "narwhave") == public_snapshot(public_page, "narwhave")
    assert "aucun accès" in dev_settings.dev_apps.text()
    assert "connecté en tant que tester" in dev_settings.gh_session.text()


def test_scenarios_4_and_7_install_and_launch_a_test_build(dev, gh, tmp_path, monkeypatch):
    publish_test_build(gh)
    write_config(tmp_path / "home", CONFIG)
    refresh(dev)
    view = dev.view("narwhave")
    assert view.dev is not None and view.test_build
    assert dev_build_action(view).label == "Installer la version de développement"
    library, app_page, _ = pages(dev)
    assert library.tiles["narwhave"].test_chip.isVisibleTo(library.tiles["narwhave"])
    app_page.show_app("narwhave")
    assert app_page.dev_frame.isVisibleTo(app_page) and app_page.dev_button.isVisibleTo(app_page)
    assert "0.4.0-beta.1" in app_page.dev_info.text() and "SHA-256" in app_page.dev_hint.text()

    dev.install_dev("narwhave")
    wait_until(lambda: "narwhave" not in dev._tasks)
    view = dev.view("narwhave")
    assert view.error is None, view.error
    assert view.status is Status.TEST_INSTALLED and view.installation.development
    assert view.installation.version == "0.4.0-beta.1"
    exe = dev.paths.apps / "narwhave" / "versions" / "0.4.0-beta.1" / "Narwhave.exe"
    assert view.installation.executable == exe and exe.is_file()
    assert dev.state.record("narwhave").channel == DEVELOPMENT
    assert primary_action(view).key == "launch"
    assert dev_build_action(view).label == "Réinstaller la version de test"
    assert [p.name for p in dev.paths.downloads.iterdir()] in ([], [OWNER_MARKER])  # package removed once installed

    launched = []
    monkeypatch.setattr(controller_module, "launch", lambda path: launched.append(path))
    dev.launch("narwhave")
    assert launched == [exe]


def test_signing_out_returns_to_the_public_interface(dev, gh, tmp_path):
    publish_test_build(gh)
    write_config(tmp_path / "home", CONFIG)
    refresh(dev)
    assert dev.view("narwhave").dev is not None
    gh.signed_in = False
    refresh(dev)
    assert dev.view("narwhave").dev is None and dev.dev_snapshot.session.state == "signed-out"


def test_install_refused_when_access_was_revoked_meanwhile(dev, gh, tmp_path):
    publish_test_build(gh)
    write_config(tmp_path / "home", CONFIG)
    refresh(dev)
    gh.repos[REPO].pull = False
    dev.install_dev("narwhave")
    wait_until(lambda: "narwhave" not in dev._tasks)
    view = dev.view("narwhave")
    assert view.installation is None and "pas accès" in (view.error or "")
    assert not any(call[1].startswith(f"repos/{REPO}/releases/assets/") for call in gh.calls)


def test_planned_app_is_never_installable_without_configuration(dev, gh, tmp_path):
    refresh(dev)  # no developer.json at all
    view = dev.view("future-app")
    assert not view.test_build and dev_build_action(view) is None and primary_action(view).key == "none"


# --- scenario 9: PLANNED -> IN_DEVELOPMENT -> AVAILABLE ---------------------------------------------------


def catalogue_with(status: str, publication: bool, version: str | None = None):
    data = copy.deepcopy(CATALOG_DATA)
    narwhave = next(app for app in data["applications"] if app["id"] == "narwhave")
    planned = {k: narwhave[k] for k in ("id", "displayName", "description", "icon", "developmentBuilds")}
    entry = {**narwhave} if publication else planned
    entry["status"] = status
    if publication:
        entry["availableVersion"] = version
    data["applications"] = [entry if app["id"] == "narwhave" else app for app in data["applications"]]
    return parse_catalog(data).get("narwhave")


def test_scenario_9_status_transitions_keep_id_and_installation(tmp_path):
    state = StateStore(tmp_path / "state.json")
    planned = catalogue_with("planned", publication=False)
    assert planned.status is AppStatus.PLANNED and AppView(planned).status is Status.PLANNED
    assert detect(planned, None, NO_SYSTEM) is None

    in_development = catalogue_with("in-development", publication=True)
    assert in_development.id == planned.id and in_development.published and not in_development.public_downloads
    exe = tmp_path / "Apps" / "narwhave" / "versions" / "0.4.0-beta.1" / "Narwhave.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    record = InstallRecord("portable", str(exe), "0.4.0-beta.1", str(exe.parent), channel=DEVELOPMENT)
    state.set_record("narwhave", record)
    installed = detect(in_development, state.record("narwhave"), NO_SYSTEM)
    assert installed.development and AppView(in_development, installed).status is Status.TEST_INSTALLED

    available = catalogue_with("available", publication=True, version="0.4.0")
    assert available.public_downloads and available.id == "narwhave"
    payload = {
        "tag_name": "v0.4.0",
        "assets": [
            {
                "name": "Narwhave-v0.4.0-win64.zip",
                "size": 1,
                "browser_download_url": "https://github.com/AoHaneX/narwhave/releases/download/v0.4.0/Narwhave-v0.4.0-win64.zip",
            }
        ],
    }
    release = parse_release(payload, available.repository)
    view = AppView(
        available, detect(available, state.record("narwhave"), NO_SYSTEM), release, resolve(available, release)
    )
    assert view.installation.executable == exe  # the test build survives the transition
    assert view.status is Status.UPDATE_AVAILABLE and primary_action(view).key == "update"  # 0.4.0 > 0.4.0-beta.1


# --- scenario 10: offline --------------------------------------------------------------------------------


def test_scenario_10_offline(dev, gh, transport, tmp_path):
    write_config(tmp_path / "home", CONFIG)
    gh.offline = True
    transport.routes.clear()  # every public request now fails like a missing network
    transport.routes[f"{API}/repos/AoHaneX/Shrimp-it/releases/latest"] = NetworkError("offline")
    transport.routes[MANTA] = NetworkError("offline")
    exe = tmp_path / "Shrimp" / "ShrimpIt.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"MZ")
    dev.state.set_record("shrimpit", InstallRecord("manual", str(exe), "1.1.1", str(exe.parent)))
    dev.rebuild_views()
    dev.check_updates(manual=True)
    wait_until(lambda: not dev.checking)
    refresh(dev)
    assert dev.offline
    assert dev.dev_snapshot.session.state == "error" and dev.view("narwhave").dev is None
    assert dev.view("shrimpit").installation.executable == exe  # installed apps stay launchable
    assert dev.view("future-app").status is Status.PLANNED


# --- icons: dynamic desaturation ------------------------------------------------------------------------------


def test_future_apps_are_desaturated_dynamically_and_sources_untouched(qapp):
    catalog = parse_catalog(copy.deepcopy(CATALOG_DATA))
    narwhave = catalog.get("narwhave")
    source = asset("apps", narwhave.icon)
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    colour = app_pixmap(narwhave, 64).toImage()
    grey = app_pixmap(narwhave, 64, greyed=True).toImage()
    opaque = 0
    saturated = 0
    for x in range(0, 64, 2):
        for y in range(0, 64, 2):
            original, faded = QColor(colour.pixelColor(x, y)), QColor(grey.pixelColor(x, y))
            if original.alpha() > 200:
                opaque += 1
                assert abs(faded.red() - faded.green()) <= 1 and abs(faded.green() - faded.blue()) <= 1
                assert abs(faded.alpha() - round(original.alpha() * 0.7)) <= 2
                saturated += original.hsvSaturation() > 40
            elif original.alpha() == 0:
                assert faded.alpha() == 0
    assert opaque > 50 and saturated > 10  # the colour version really is in colour
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before


# --- scenario 11: nothing secret is shipped ----------------------------------------------------------------


TOKEN = re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b|Authorization:\s*Bearer")


def shipped_files() -> list[Path]:
    files = [ROOT / "catalog.json", ROOT / "catalog.schema.json", ROOT / "docs" / "developer.example.json"]
    files += [p for p in (ROOT / "src").rglob("*") if p.is_file() and p.suffix in (".py", ".json", ".txt", ".md")]
    files += [p for p in (ROOT / "packaging").rglob("*") if p.is_file() and p.suffix in (".py", ".spec", ".iss")]
    return files


def test_scenario_11_no_secret_in_distributed_files():
    for path in shipped_files():
        assert not TOKEN.search(path.read_text(encoding="utf-8", errors="replace")), path


def test_developer_configuration_is_never_bundled():
    spec = (ROOT / "packaging" / "reefkit.spec").read_text(encoding="utf-8")
    inno = (ROOT / "packaging" / "reefkit.iss").read_text(encoding="utf-8-sig")
    assert "developer" not in spec.lower() and "developer" not in inno.lower()
    catalogue = (ROOT / "catalog.json").read_text(encoding="utf-8")
    assert "private_apps" not in catalogue and "asset_pattern" not in catalogue


def test_example_configuration_is_anonymised_and_inert():
    import json

    from reefkit_launcher.core.devaccess import ConfigError

    example = json.loads((ROOT / "docs" / "developer.example.json").read_text(encoding="utf-8"))
    with pytest.raises(ConfigError, match="OWNER"):
        parse_config(example)  # as shipped, it can never point anywhere


def test_source_never_asks_github_cli_for_a_token():
    source = (ROOT / "src" / "reefkit_launcher" / "core" / "devaccess.py").read_text(encoding="utf-8")
    assert source.count('("auth", "token")') == 1  # only in the FORBIDDEN list
    for path in (ROOT / "src").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "--show-token" not in text and '"auth", "token"' not in text.replace('("auth", "token")', "")


def test_open_app_dialog_retries_the_test_build_not_the_public_install(dev, gh, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    publish_test_build(gh)
    write_config(tmp_path / "home", CONFIG)
    refresh(dev)
    dev.install_dev("narwhave")
    wait_until(lambda: "narwhave" not in dev._tasks)
    _, app_page, _ = pages(dev)
    app_page.show_app("narwhave")

    calls, buttons = [], []

    def fake_exec(box):
        buttons.extend(button.text() for button in box.buttons())
        monkeypatch.setattr(dev, "install", lambda app_id, automatic=False: calls.append(("install", app_id)))
        monkeypatch.setattr(dev, "install_dev", lambda app_id: calls.append(("install_dev", app_id)))
        return 0

    monkeypatch.setattr(QMessageBox, "exec", fake_exec)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: box.defaultButton())
    dev.installer.running = lambda folder: [Path(folder) / "Narwhave.exe"]
    dev.install_dev("narwhave")  # the test build is open: the dialog shows, then "Réessayer" is clicked
    assert calls == [("install_dev", "narwhave")]
    assert "Annuler" in buttons and "Reporter" not in buttons


def test_test_build_install_waits_for_the_cache_cleaning(dev, gh, tmp_path):
    publish_test_build(gh)
    write_config(tmp_path / "home", CONFIG)
    refresh(dev)
    messages = []
    dev.message.connect(lambda level, text: messages.append(level))
    dev._cleaning = True
    dev.install_dev("narwhave")
    assert "narwhave" not in dev._tasks and dev.view("narwhave").task is None
    assert messages[-1] == "error"
    dev._cleaning = False
