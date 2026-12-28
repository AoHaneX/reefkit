"""The blue dot: new applications, new versions and editorial notes since the user last looked, never for what was
already there on the first run, never for an application still hidden, and distinct from the update badge."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from PySide6.QtGui import QColor, QImage, QPixmap

from reefkit_launcher.core import news
from reefkit_launcher.core.catalog import parse_catalog
from reefkit_launcher.ui.app_page import AppPage
from reefkit_launcher.ui.library_page import LibraryPage
from reefkit_launcher.ui.sidebar import Sidebar
from reefkit_launcher.ui.widgets import badge_dot
from tests.conftest import CATALOG_DATA
from tests.test_preferences import make  # noqa: F401  (fixture: a registry with a hidden application)


def entry(note: str = "", app_id: str = "shrimpit"):
    data = json.loads(json.dumps(CATALOG_DATA))
    next(a for a in data["applications"] if a["id"] == app_id)["news"] = note
    return parse_catalog(data).get(app_id)


def test_the_rules_of_the_dot():
    plain, noted = entry(), entry("Nouveau : export WebP")
    seen = {"shrimpit": "1.0.0|"}
    assert news.unread(plain, "1.0.0", {}) == news.NEW_APPLICATION  # never seen: new to this launcher
    assert news.unread(plain, "1.0.0", seen) == ""  # same version: nothing
    assert news.unread(plain, "1.1.0", seen) == "Nouvelle version 1.1.0"
    assert news.unread(plain, "0.9.0", seen) == "" and news.unread(plain, None, seen) == ""  # never for a step back
    assert news.unread(plain, "1.1.0", {"shrimpit": "|"}) == ""  # first seen offline: learning a version is not news
    assert news.unread(noted, "1.0.0", seen) == "Nouveauté : Nouveau : export WebP"
    assert news.unread(noted, "1.1.0", seen).startswith("Nouveauté")  # the editorial note comes first
    assert news.unread(noted, "1.0.0", {"shrimpit": "1.0.0|Nouveau : export WebP"}) == ""  # already seen
    assert news.unread(noted, "1.0.0", {"shrimpit": "1.0.0|Ancienne note"}) != ""  # a new note rings again
    assert news.silent_updates([(plain, "1.2.0")], {"shrimpit": "|"}, True) == {"shrimpit": "1.2.0|"}
    assert news.silent_updates([(plain, "1.2.0")], {"shrimpit": "1.0.0|"}, True) == {}  # a real new version is kept
    assert news.silent_updates([(noted, "1.2.0")], {}, False) == {"shrimpit": "1.2.0|Nouveau : export WebP"}


def dotted(ctl) -> list[str]:
    return sorted(app_id for app_id, view in ctl.views.items() if view.news)


def test_nothing_is_new_on_the_first_run_nor_when_upgrading_from_1_3_0(launcher):
    ctl = launcher()
    assert dotted(ctl) == [] and ctl.state.state.news_ready
    stored = json.loads(ctl.paths.state_file.read_text(encoding="utf-8"))["news_seen"]
    assert set(stored) == set(ctl.views)  # every application of the catalogue, recorded as seen
    assert dotted(launcher()) == []  # and again after a restart
    # A state file written by 1.3.0 has no such key: the applications already there are not announced.
    old = json.loads(ctl.paths.state_file.read_text(encoding="utf-8"))
    del old["news_seen"]
    ctl.paths.state_file.write_text(json.dumps(old), encoding="utf-8")
    upgraded = launcher()
    assert dotted(upgraded) == [] and upgraded.state.state.news_ready


def test_a_new_application_and_a_new_version_light_the_dot_until_the_page_is_opened(launcher):
    ctl = launcher()
    latest = ctl.view("octotap").latest_version
    ctl.state.state.news_seen.pop("narwhave")  # unknown when the dots were first recorded
    ctl.state.state.news_seen["octotap"] = "0.0.1|"  # the user saw an older release
    ctl.state.save()
    restarted = launcher()
    assert dotted(restarted) == ["narwhave", "octotap"]
    assert restarted.view("narwhave").news == "Nouvelle application"
    assert restarted.view("octotap").news == f"Nouvelle version {latest}"
    assert dotted(launcher()) == ["narwhave", "octotap"]  # a restart does not clear it: only opening the page does
    restarted.mark_news_seen("narwhave")
    assert dotted(restarted) == ["octotap"] and restarted.view("octotap").news
    again = launcher()
    assert dotted(again) == ["octotap"]  # narwhave stays seen after a restart
    again.mark_news_seen("octotap")
    assert dotted(launcher()) == []


def test_opening_the_page_of_an_application_clears_its_dot_and_only_its_dot(launcher, qapp):
    ctl = launcher()
    ctl.state.state.news_seen.update({"octotap": "0.0.1|", "coralpick": "0.0.1|"})
    ctl.state.save()
    ctl = launcher()
    page = AppPage(ctl)
    page.show_app("octotap")
    assert dotted(ctl) == ["coralpick"]
    page.deleteLater()


def test_an_editorial_note_rings_again_when_its_text_changes(launcher):
    ctl = launcher()
    view = ctl.view("octotap")
    with_note = replace(view.app, news="Nouveau : mode nuit")
    ctl.views["octotap"] = ctl._with_detection(view.with_(app=with_note))
    assert ctl.view("octotap").news == "Nouveauté : Nouveau : mode nuit"
    ctl.mark_news_seen("octotap")
    assert ctl.view("octotap").news == "" and ctl.state.state.news_seen["octotap"].endswith("|Nouveau : mode nuit")
    ctl.views["octotap"] = ctl._with_detection(ctl.view("octotap"))
    assert ctl.view("octotap").news == ""  # same text: quiet
    ctl.views["octotap"] = ctl._with_detection(
        ctl.view("octotap").with_(app=replace(with_note, news="Nouveau : export"))
    )
    assert ctl.view("octotap").news == "Nouveauté : Nouveau : export"


def test_a_hidden_application_never_gets_a_dot_and_an_unlock_is_not_announced_twice(make):  # noqa: F811
    ctl = make()
    assert "reef-ghost" not in ctl.views and "reef-ghost" not in ctl.state.state.news_seen  # nobody knows it exists
    assert ctl.redeem("boo").new
    assert "reef-ghost" in ctl.views and ctl.view("reef-ghost").news == ""  # the unlock card already said it
    assert "reef-ghost" in ctl.state.state.news_seen and dotted(ctl) == []
    assert dotted(make()) == []


def test_the_dot_is_independent_of_the_update_badge_and_is_shown_where_the_icon_is(launcher, qapp):
    ctl = launcher()
    ctl.state.state.news_seen["octotap"] = "0.0.1|"
    ctl.state.save()
    ctl = launcher()
    view = ctl.view("octotap")
    assert view.news and not view.update_available  # an application can have news without an update
    library = LibraryPage(ctl)
    tile = library.tiles["octotap"]
    assert "Nouvelle version" in tile.toolTip()
    quiet = library.tiles["narwhave"].icon.pixmap().toImage()
    assert tile.icon.pixmap().toImage() != quiet
    sidebar = Sidebar()
    sidebar.set_apps(ctl.library_views())
    button = sidebar.app_buttons["octotap"]
    assert "Nouvelle version" in button.toolTip()
    ctl.mark_news_seen("octotap")
    sidebar.update_app(ctl.view("octotap"))
    library.populate()
    assert "Nouvelle version" not in sidebar.app_buttons["octotap"].toolTip()
    library.deleteLater()
    sidebar.deleteLater()


@pytest.mark.parametrize("ratio", [1.0, 1.5, 2.0])
def test_the_dot_sits_in_the_top_right_corner_at_any_screen_scale(qapp, ratio):
    side = 32
    pixmap = QPixmap(round(side * ratio), round(side * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(QColor("black"))
    radius = max(5, side // 7)
    blue = badge_dot(pixmap, "news")
    cyan = badge_dot(pixmap, "update")
    second = badge_dot(badge_dot(pixmap, "update"), "news", slot=1)

    def pixel(image: QPixmap, x: float, y: float) -> QColor:
        picture: QImage = image.toImage()
        return picture.pixelColor(round(x * ratio), round(y * ratio))

    corner = (side - radius - 1, radius + 1)  # logical coordinates, whatever the density
    assert pixel(blue, *corner).blue() > 200 and pixel(blue, *corner).red() < 60  # the blue of the charter
    assert pixel(cyan, *corner) != pixel(blue, *corner)  # distinct from the update dot
    assert pixel(blue, 4, side - 4) == QColor("black")  # nothing elsewhere
    left = (corner[0] - (2 * radius + 2), corner[1])
    assert pixel(second, *left).blue() > 200 and pixel(second, *left).red() < 60  # slot 1: next to the first dot
    assert pixel(second, *corner) == pixel(cyan, *corner)  # the update dot kept the corner
    assert blue.devicePixelRatio() == ratio and blue.size() == pixmap.size()
