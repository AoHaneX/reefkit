"""Favourites: a star per application, kept on disk, independent of the installation, usable as filter and sort."""

import json

from reefkit_launcher.core.library import AppView, Filter, apply_filter
from reefkit_launcher.core.storage import Settings
from reefkit_launcher.ui.library_page import LibraryPage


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
    page.deleteLater()
