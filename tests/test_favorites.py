"""Favourites: a star per application, kept on disk, independent of the installation, usable as filter and sort."""

import json

from PySide6.QtGui import QIcon

from reefkit_launcher.core.library import AppView, Filter, TaskState, apply_filter
from reefkit_launcher.core.storage import InstallRecord, Settings
from reefkit_launcher.ui.library_page import LibraryPage
from reefkit_launcher.ui.tray import Tray


def views(catalog, *starred):
    return [AppView(app, favorite=app.id in starred) for app in catalog.applications]


def names(found):
    return [view.app.id for view in found]


def test_filter_and_sort_work_with_search_and_the_other_filters(catalog):
    everything = views(catalog, "shrimpit", "octotap")
    only = names(apply_filter(everything, Filter.FAVORITES))
    assert only == ["octotap", "shrimpit"]  # alphabetical, nothing else
    assert names(apply_filter(everything, Filter.FAVORITES, "shrimp")) == ["shrimpit"]  # the search still narrows
    assert names(apply_filter(everything, Filter.INSTALLED)) == []  # no star changes what installed means
    default = names(apply_filter(everything, Filter.ALL))
    first = names(apply_filter(everything, Filter.ALL, favorites_first=True))
    assert first[:2] == ["octotap", "shrimpit"] and sorted(first) == sorted(default)  # a reorder, never a filter
    assert first[2:] == [app for app in default if app not in ("octotap", "shrimpit")]  # the rest keeps its order


def test_a_star_survives_a_restart_and_an_uninstall_and_needs_no_installation(launcher):
    ctl = launcher()
    assert ctl.view("shrimpit") is not None and not ctl.view("shrimpit").installed
    ctl.set_favorite("shrimpit", True)  # not installed: allowed
    ctl.set_favorite("shrimpit", True)  # and idempotent
    ctl.set_favorite("not-an-application", True)  # unknown: ignored, nothing written
    assert ctl.view("shrimpit").favorite and ctl.settings.favorites == ["shrimpit"]
    assert json.loads(launcher.paths.settings_file.read_text(encoding="utf-8"))["favorites"] == ["shrimpit"]
    restarted = launcher()
    assert restarted.is_favorite("shrimpit") and restarted.view("shrimpit").favorite
    restarted.state.set_record("shrimpit", None)  # what an uninstall does to its record
    restarted.rebuild_views()
    assert restarted.view("shrimpit").favorite
    restarted.toggle_favorite("shrimpit")
    assert launcher().settings.favorites == []


def test_a_settings_file_of_version_1_3_0_loads_without_favorites(launcher):
    launcher.paths.settings_file.write_text(json.dumps({"close_to_tray": True, "app_order": ["octotap"]}), "utf-8")
    ctl = launcher()
    assert ctl.settings.favorites == [] and not ctl.settings.favorites_first and ctl.settings.close_to_tray
    assert ctl.settings.app_order == ["octotap"]
    assert Settings.defaults().favorites == []


def test_the_library_filters_by_favourites_and_the_page_star_toggles(launcher, qapp):
    ctl = launcher()
    page = LibraryPage(ctl)
    page.set_filter(Filter.FAVORITES)
    assert not any(tile.isVisibleTo(page) for tile in page.tiles.values())  # no favourite yet: the empty message
    assert "étoile" in page.empty_label.text()
    page.tiles["octotap"].star.click()  # the tile's own star
    assert ctl.is_favorite("octotap")
    assert [app_id for app_id, tile in page.tiles.items() if not tile.isHidden()] == ["octotap"]
    assert page.tiles["octotap"].star.favorite and "Retirer" in page.tiles["octotap"].star.toolTip()
    page.favorites_first.setChecked(True)
    assert ctl.settings.favorites_first and launcher().settings.favorites_first
    ctl.reset_settings()  # the button follows what the settings now say, whoever changed them
    assert not ctl.settings.favorites_first and not page.favorites_first.isChecked()
    page.deleteLater()


# --- notification area: « Lancer » lists the favourites that can really be launched -------------------------------


def launchers(ctl):
    return [(view.app.id, view.app.display_name, QIcon()) for view in ctl.launchable_favorites()]


def install_fake(ctl, app_id, executable_name, version="1.0.0"):
    """A portable copy on disk, known to the launcher (the executable only has to exist)."""
    folder = ctl.paths.apps / app_id / "versions" / version
    folder.mkdir(parents=True)
    (folder / executable_name).write_bytes(b"MZ")
    ctl.state.set_record(app_id, InstallRecord("portable", str(folder / executable_name), version, str(folder)))
    ctl.rebuild_views()
    return folder / executable_name


def test_the_tray_submenu_lists_installed_favourites_with_their_icons_and_launches_one(launcher, qapp):
    ctl = launcher()
    tray = Tray(QIcon(), launchers=lambda: launchers(ctl))
    tray.refresh_launchers()
    assert not tray.launch_menu.menuAction().isEnabled() and not tray.launch_menu.actions()  # nothing yet: greyed out
    install_fake(ctl, "shrimpit", "ShrimpIt.exe")
    install_fake(ctl, "octotap", "OctoTap.exe")
    ctl.set_favorite("octotap", True)
    ctl.set_favorite("coralpick", True)  # starred but not installed: not launchable
    ctl.set_favorite("shrimpit", True)
    tray.refresh_launchers()
    labels = [action.text() for action in tray.launch_menu.actions()]
    assert labels == [view.app.display_name for view in ctl.launchable_favorites()]
    assert set(labels) == {"OctoTap", "Shrimp'It"} and tray.launch_menu.menuAction().isEnabled()
    asked = []
    tray.launch_requested.connect(asked.append)
    tray.launch_menu.actions()[0].trigger()
    assert asked == [ctl.launchable_favorites()[0].app.id]
    ctl.set_favorite("octotap", False)  # a star removed: the next opening no longer lists it
    tray.refresh_launchers()
    assert [action.text() for action in tray.launch_menu.actions()] == ["Shrimp'It"]
    tray.deleteLater()


def test_a_favourite_whose_executable_vanished_or_that_has_a_task_running_is_not_offered(launcher):
    ctl = launcher()
    exe = install_fake(ctl, "shrimpit", "ShrimpIt.exe")
    ctl.set_favorite("shrimpit", True)
    assert [v.app.id for v in ctl.launchable_favorites()] == ["shrimpit"]
    for stage in ("uninstall", "install", "compare"):  # being removed, updated or repaired: its page has no « Lancer »
        ctl._set(ctl.view("shrimpit").with_(task=TaskState(stage)))
        assert ctl.launchable_favorites() == [], stage
    ctl._set(ctl.view("shrimpit").with_(task=None))
    exe.unlink()
    assert ctl.launchable_favorites() == []
    assert ctl.view("shrimpit").favorite  # the star itself is untouched
