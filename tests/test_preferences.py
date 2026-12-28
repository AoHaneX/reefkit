"""Export and import of the launcher preferences: what a file may carry, what it can never change, and what
happens when it is wrong or when a write fails. Fictive secrets only (see ``test_secrets.manifest``)."""

from __future__ import annotations

import json
from datetime import datetime

import pytest

from reefkit_launcher.core import preferences
from reefkit_launcher.core.detection import Probes
from reefkit_launcher.core.preferences import FORMAT, SCHEMA, PreferencesError
from reefkit_launcher.core.storage import Settings
from reefkit_launcher.paths import AppPaths
from reefkit_launcher.ui import controller as controller_module
from reefkit_launcher.ui import settings_page as settings_module
from reefkit_launcher.ui.controller import Controller
from reefkit_launcher.ui.settings_page import SettingsPage
from tests.conftest import response
from tests.test_secrets import manifest
from tests.test_ui_controller import MANTA, cleanup_qt_objects  # noqa: F401  (autouse fixture)


@pytest.fixture
def make(qapp, tmp_path, transport, monkeypatch):
    """Controllers on one home folder (``make.paths``), the secrets registry being ``manifest()``."""
    registry = tmp_path / "secrets.json"
    registry.write_text(json.dumps(manifest()), encoding="utf-8")
    monkeypatch.setattr(controller_module, "bundled_secrets", lambda: registry)
    probes = Probes(uninstall_entries=lambda a, k: [], file_version=lambda p: None, expand=lambda p: "Z:/none")
    paths = AppPaths(tmp_path / "home")
    paths.ensure()
    transport.routes[MANTA] = response(404, {"message": "Not Found"})
    started = []

    def build() -> Controller:
        controller = Controller(paths, Settings.load(paths.settings_file), transport, probes)
        started.append(controller)
        return controller

    build.paths = paths
    build.registry = registry
    yield build
    for controller in started:
        controller.shutdown()
        controller.runner._graveyard.clear()
        controller.deleteLater()
    qapp.processEvents()


def exported(ctl, tmp_path, name="export.json"):
    path = tmp_path / name
    assert ctl.export_preferences(path) is None
    return path


def customise(ctl):
    """Preferences worth carrying: a few switches, favourites, an order and a free variant."""
    ctl.settings.close_to_tray = True
    ctl.settings.tool_suggestions = False
    ctl.set_favorites_first(True)
    ctl.set_favorite("shrimpit", True)
    ctl.set_favorite("octotap", True)
    ctl.set_app_order(["octotap", "shrimpit"])
    ctl.set_mascot("octotap", "octotap/open")
    ctl.save_settings()


def test_a_restore_on_another_launcher_brings_back_the_preferences(make, tmp_path):
    first = make()
    customise(first)
    path = exported(first, tmp_path)
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["format"] == FORMAT and document["schema"] == SCHEMA and document["settings"]["close_to_tray"]

    fresh = AppPaths(tmp_path / "other-pc")
    fresh.ensure()
    second = Controller(fresh, Settings(), first.transport, first.probes)
    try:
        plan = second.prepare_import(path)
        assert not plan.empty and any("Favoris ajoutés" in line for line in plan.changes)
        assert second.apply_import(plan) is None
        assert second.settings.close_to_tray and not second.settings.tool_suggestions
        assert sorted(second.settings.favorites) == ["octotap", "shrimpit"] and second.settings.favorites_first
        assert second.view("octotap").mascot_id == "octotap/open" and second.view("shrimpit").favorite
        assert second.app_order()[:2] == ["octotap", "shrimpit"] or second.settings.app_order[:2] == [
            "octotap",
            "shrimpit",
        ]
        assert Settings.load(fresh.settings_file).favorites_first  # saved, not only in memory
        assert second.prepare_import(path).empty  # importing it again changes nothing
    finally:
        second.shutdown()
        second.runner._graveyard.clear()
        second.deleteLater()


def test_the_export_never_carries_secrets_unlocks_paths_or_hidden_content(make, tmp_path):
    ctl = make()
    assert ctl.redeem("boo").new  # hidden application + a locked variant of Shrimp'It
    ctl.set_mascot("shrimpit", "shrimpit/neon")
    ctl.set_favorite("reef-ghost", True)
    ctl.set_favorite("octotap", True)
    ctl.settings.remote_catalog_url = "https://raw.githubusercontent.com/AoHaneX/x/catalog.json"
    ctl.settings.assistant_files = {"claude": "C:/Users/me/secret-config.json"}
    ctl.settings.window_geometry = "QUJD"
    ctl.settings.install_updates_automatically = True
    ctl.save_settings()
    text = exported(ctl, tmp_path).read_text(encoding="utf-8")
    document = json.loads(text)
    for forbidden in ("reef-ghost", "neon", "BOO", "boo", "raw.githubusercontent", "secret-config", "QUJD", "unlocked"):
        assert forbidden not in text
    assert set(document["settings"]) == {*preferences.BOOLEANS, *preferences.INTEGERS, *preferences.LISTS}
    assert "install_updates_automatically" not in document["settings"]  # a permission, asked for in the UI only
    assert document["settings"]["favorites"] == ["octotap"]
    assert "shrimpit" not in document["mascots"]  # a variant a code unlocked is left out, so a restore keeps it
    document["mascots"]["shrimpit"] = "shrimpit/default"  # a file made elsewhere asks for the official one
    path = tmp_path / "official.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    plan = ctl.prepare_import(path)
    assert "shrimpit" not in plan.mascots and not any("Shrimp'It" in line for line in plan.changes)
    assert ctl.apply_import(plan) is None and ctl.state.state.mascots["shrimpit"] == "shrimpit/neon"


def test_a_hostile_file_can_only_change_the_listed_preferences(make, tmp_path):
    ctl = make()
    ctl.settings.favorites = ["shrimpit"]
    ctl.save_settings()
    before = (ctl.paths.settings_file.read_bytes(), ctl.state.path.read_bytes() if ctl.state.path.is_file() else b"")
    hostile = {
        "format": FORMAT,
        "schema": SCHEMA,
        "settings": {
            "check_updates_automatically": True,
            "remote_catalog_url": "https://evil.example/catalog.json",
            "install_updates_automatically": True,
            "assistant_files": {"claude": "C:/evil.json"},
            "window_geometry": "AAAA",
            "unlocked": {"application:reef-ghost": "2026-01-01"},
            "installs": {"manta": {"kind": "manual", "executable": "C:/evil.exe"}},
            "token": "ghp_secret",
            "favorites": ["shrimpit"],
        },
        "mascots": {},
        "codes": ["boo"],
        "run": "calc.exe",
    }
    path = tmp_path / "hostile.json"
    path.write_text(json.dumps(hostile), encoding="utf-8")
    plan = ctl.prepare_import(path)
    assert plan.empty and not plan.changes  # nothing differs, and nothing unknown is carried
    assert ctl.apply_import(plan) is None
    assert ctl.settings.remote_catalog_url == "" and not ctl.settings.install_updates_automatically
    assert ctl.settings.assistant_files == {} and ctl.state.state.unlocked == {} and ctl.state.state.installs == {}
    assert before[0] == ctl.paths.settings_file.read_bytes()


@pytest.mark.parametrize(
    "content",
    [
        b"not json at all",
        b"\xff\xfe\x00binary",
        b"[]",
        json.dumps({"format": "something-else", "schema": 1, "settings": {}}).encode(),
        json.dumps({"format": FORMAT, "settings": {}}).encode(),
        json.dumps({"format": FORMAT, "schema": True, "settings": {}}).encode(),
        json.dumps({"format": FORMAT, "schema": SCHEMA + 1, "settings": {}}).encode(),
        json.dumps({"format": FORMAT, "schema": 1}).encode(),
        json.dumps({"format": FORMAT, "schema": 1, "settings": {"close_to_tray": "yes"}}).encode(),
        json.dumps({"format": FORMAT, "schema": 1, "settings": {"favorites": "shrimpit"}}).encode(),
        json.dumps({"format": FORMAT, "schema": 1, "settings": {"favorites": [1]}}).encode(),
        json.dumps({"format": FORMAT, "schema": 1, "settings": {}, "mascots": ["a"]}).encode(),
        json.dumps({"format": FORMAT, "schema": 1, "settings": {}, "mascots": {"a": 1}}).encode(),
        json.dumps({"format": FORMAT, "schema": 1, "settings": {"favorites": ["x"] * 600}}).encode(),
        b"[" * 100_000,
        b" " * (preferences.MAX_BYTES + 1),
    ],
)
def test_an_unusable_file_is_refused_with_a_message_and_changes_nothing(make, tmp_path, content):
    ctl = make()
    ctl.set_favorite("shrimpit", True)
    snapshot = ctl.paths.settings_file.read_bytes()
    path = tmp_path / "bad.json"
    path.write_bytes(content)
    with pytest.raises(PreferencesError) as raised:
        ctl.prepare_import(path)
    assert str(raised.value) and "Traceback" not in str(raised.value)
    assert ctl.paths.settings_file.read_bytes() == snapshot
    with pytest.raises(PreferencesError):
        ctl.prepare_import(tmp_path / "missing.json")


def test_references_to_unavailable_applications_and_variants_are_ignored_not_applied(make, tmp_path):
    ctl = make()
    document = {
        "format": FORMAT,
        "schema": SCHEMA,
        "settings": {"favorites": ["octotap", "nowhere", "reef-ghost"], "app_order": ["nowhere", "octotap"]},
        "mascots": {
            "shrimpit": "shrimpit/neon",  # a variant a code unlocks: not unlocked here
            "narwhave": "shrimpit/default",  # another application's variant
            "nowhere": "nowhere/default",
            "octotap": "octotap/open",  # free: fine
        },
    }
    path = tmp_path / "file.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    plan = ctl.prepare_import(path)
    assert plan.settings["favorites"] == ["octotap"] and plan.mascots == {"octotap": "octotap/open"}
    assert plan.ignored and plan.ignored[0].startswith("6 ")  # 2 favourites, 1 order entry, 3 mascots
    assert ctl.apply_import(plan) is None
    assert ctl.view("shrimpit").mascot_id == "shrimpit/default" and "reef-ghost" not in ctl.views
    assert ctl.state.state.unlocked == {}  # a file never unlocks anything
    assert "nowhere" not in ctl.settings.app_order


def test_the_favourites_of_a_hidden_application_survive_an_import(make, tmp_path):
    ctl = make()
    ctl.redeem("boo")
    ctl.set_favorite("reef-ghost", True)
    path = tmp_path / "file.json"
    path.write_text(
        json.dumps({"format": FORMAT, "schema": SCHEMA, "settings": {"favorites": ["octotap"]}}), encoding="utf-8"
    )
    assert ctl.apply_import(ctl.prepare_import(path)) is None
    assert sorted(ctl.settings.favorites) == ["octotap", "reef-ghost"]


def test_applying_an_import_saves_the_previous_preferences_first_and_that_file_restores_them(make, tmp_path):
    ctl = make()
    customise(ctl)
    original = exported(ctl, tmp_path, "original.json")
    other = tmp_path / "other.json"
    other.write_text(
        json.dumps(
            {
                "format": FORMAT,
                "schema": SCHEMA,
                "settings": {"close_to_tray": False, "favorites": [], "favorites_first": False},
                "mascots": {"octotap": "octotap/default"},
            }
        ),
        encoding="utf-8",
    )
    assert ctl.apply_import(ctl.prepare_import(other)) is None
    assert (
        not ctl.settings.close_to_tray
        and ctl.settings.favorites == []
        and ctl.view("octotap").mascot_id == "octotap/default"
    )
    backups = sorted((ctl.paths.home / preferences.BACKUP_FOLDER).glob(preferences.BACKUP_PATTERN))
    assert len(backups) == 1
    assert ctl.apply_import(ctl.prepare_import(backups[0])) is None  # the backup is an ordinary export file
    assert ctl.settings.close_to_tray and sorted(ctl.settings.favorites) == ["octotap", "shrimpit"]
    assert ctl.view("octotap").mascot_id == "octotap/open"
    assert (
        json.loads(original.read_text(encoding="utf-8"))["settings"]
        == json.loads(exported(ctl, tmp_path, "again.json").read_text(encoding="utf-8"))["settings"]
    )


def test_only_the_last_backups_are_kept(tmp_path):
    folder = tmp_path / "backups"
    document = {"format": FORMAT, "schema": SCHEMA, "settings": {}}
    for minute in range(preferences.KEEP_BACKUPS + 3):
        preferences.write_backup(folder, document, datetime(2026, 12, 28, 10, minute, 0))
    kept = sorted(folder.glob(preferences.BACKUP_PATTERN))
    assert len(kept) == preferences.KEEP_BACKUPS and "100700" in kept[-1].name  # the newest ones


def test_a_failed_write_restores_the_previous_preferences(make, tmp_path, monkeypatch):
    ctl = make()
    customise(ctl)
    path = tmp_path / "file.json"
    path.write_text(
        json.dumps(
            {
                "format": FORMAT,
                "schema": SCHEMA,
                "settings": {"close_to_tray": False, "favorites": ["narwhave"]},
                "mascots": {"octotap": "octotap/default"},
            }
        ),
        encoding="utf-8",
    )
    plan = ctl.prepare_import(path)
    real_save = Settings.save
    calls = []

    def failing_save(self, target):
        calls.append(target)
        if len(calls) == 1:  # the import's own write; the rollback's write goes through
            raise OSError("disk full")
        real_save(self, target)

    monkeypatch.setattr(Settings, "save", failing_save)
    assert "rétablis" in ctl.apply_import(plan)
    assert ctl.settings.close_to_tray and sorted(ctl.settings.favorites) == ["octotap", "shrimpit"]
    assert Settings.load(ctl.paths.settings_file).close_to_tray
    assert ctl.view("octotap").mascot_id == "octotap/open"


def test_a_failed_mascot_write_restores_settings_and_mascots(make, tmp_path, monkeypatch):
    ctl = make()
    customise(ctl)
    path = tmp_path / "file.json"
    path.write_text(
        json.dumps(
            {
                "format": FORMAT,
                "schema": SCHEMA,
                "settings": {"close_to_tray": False},
                "mascots": {"octotap": "octotap/default"},
            }
        ),
        encoding="utf-8",
    )
    plan = ctl.prepare_import(path)
    real = type(ctl.state).save

    def failing_save(self):
        raise OSError("locked")

    monkeypatch.setattr(type(ctl.state), "save", failing_save)
    assert "rétablis" in ctl.apply_import(plan)
    monkeypatch.setattr(type(ctl.state), "save", real)
    assert ctl.settings.close_to_tray and Settings.load(ctl.paths.settings_file).close_to_tray
    assert ctl.state.state.mascots == {"octotap": "octotap/open"}


def test_no_backup_means_no_change(make, tmp_path, monkeypatch):
    ctl = make()
    ctl.set_favorite("shrimpit", True)
    path = tmp_path / "file.json"
    path.write_text(json.dumps({"format": FORMAT, "schema": SCHEMA, "settings": {"favorites": []}}), encoding="utf-8")
    plan = ctl.prepare_import(path)

    def refuse(*args, **kwargs):
        raise OSError("read-only")

    monkeypatch.setattr(preferences, "write_backup", refuse)
    assert "sauvegarde automatique" in ctl.apply_import(plan)
    assert ctl.settings.favorites == ["shrimpit"]


def test_the_settings_page_asks_before_it_applies_and_reports_a_bad_file(make, tmp_path, monkeypatch, qapp):
    ctl = make()
    page = SettingsPage(ctl)
    good = tmp_path / "good.json"
    good.write_text(
        json.dumps({"format": FORMAT, "schema": SCHEMA, "settings": {"favorites": ["octotap"]}}), encoding="utf-8"
    )
    shown = []
    chosen = {"file": str(good)}
    monkeypatch.setattr(settings_module.QFileDialog, "getOpenFileName", lambda *a, **k: (chosen["file"], ""))
    answers = {"question": settings_module.QMessageBox.StandardButton.No}

    def question(parent, title, text):
        shown.append(text)
        return answers["question"]

    monkeypatch.setattr(settings_module.QMessageBox, "question", staticmethod(question))
    monkeypatch.setattr(settings_module.QMessageBox, "information", staticmethod(lambda p, t, text: shown.append(text)))
    monkeypatch.setattr(settings_module.QMessageBox, "warning", staticmethod(lambda p, t, text: shown.append(text)))
    page._import()
    assert "Favoris ajoutés : OctoTap" in shown[-1] and "backups" in shown[-1]
    assert ctl.settings.favorites == []  # « Non »: nothing happened
    answers["question"] = settings_module.QMessageBox.StandardButton.Yes
    page._import()
    assert ctl.settings.favorites == ["octotap"] and shown[-1] == "Paramètres importés."
    chosen["file"] = str(tmp_path / "missing.json")
    page._import()
    assert "n'a pas pu être lu" in shown[-1]
    page.deleteLater()


def test_the_backup_is_as_shareable_as_an_export_and_an_export_never_overwrites_the_launchers_files(make, tmp_path):
    ctl = make()
    assert ctl.redeem("boo").new
    ctl.set_mascot("shrimpit", "shrimpit/neon")
    ctl.set_favorite("reef-ghost", True)
    ctl.set_favorite("octotap", True)
    path = exported(ctl, tmp_path)
    ctl.set_favorite("octotap", False)  # so that the import has something to change
    assert ctl.apply_import(ctl.prepare_import(path)) is None
    backups = sorted((ctl.paths.home / preferences.BACKUP_FOLDER).glob(preferences.BACKUP_PATTERN))
    assert len(backups) == 1
    text = backups[0].read_text(encoding="utf-8")
    assert "reef-ghost" not in text and "neon" not in text

    for own in (ctl.paths.settings_file, ctl.paths.state_file, ctl.paths.usage_file):
        own.touch()
        before = own.read_bytes()
        assert "fichier de ReefKit" in ctl.export_preferences(own)
        assert own.read_bytes() == before
