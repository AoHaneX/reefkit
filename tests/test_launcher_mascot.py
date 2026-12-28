"""ReefKit's own mascot (the logo of the sidebar, Rifty): the official one by default, variants declared in the
registry like any other mascot, a gallery, persistence, and the click that still checks for updates."""

from __future__ import annotations

import json

import pytest
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QLabel

from reefkit_launcher.core.animations import Behaviour, Clip
from reefkit_launcher.ui import mascot_effects, mascot_window
from reefkit_launcher.ui.main_window import MainWindow
from reefkit_launcher.ui.mascot_window import MascotWindow
from reefkit_launcher.ui.settings_page import SettingsPage
from reefkit_launcher.ui.unlock_card import UnlockCard
from tests.test_preferences import make  # noqa: F401  (fixture: controllers on a registry we can write)
from tests.test_secrets import manifest

REWARDS = [
    {"id": "mascot:reefkit/neon", "name": "Rifty néon", "icon": "shrimpit-fried.png", "free": True},
    {
        "id": "mascot:reefkit/night",
        "name": "Rifty de nuit",
        "icon": "shrimpit-golden.png",
        "card": {"title": "Rifty de nuit", "description": "Il veille sur le récif."},
    },
]
CODES = {"nuit": ["mascot:reefkit/night"]}


def registry(rewards) -> str:
    return json.dumps(manifest(rewards=rewards, codes=CODES, officialNames={"reefkit": "Rifty"}))


@pytest.fixture
def rifty(make):  # noqa: F811
    make.registry.write_text(registry(REWARDS), encoding="utf-8")
    return make


def test_the_official_mascot_is_rifty_and_is_the_only_one_until_a_registry_adds_more(launcher):
    ctl = launcher()
    assert ctl.launcher_mascot().id == "reefkit/default" and ctl.launcher_mascot().name == "Rifty"
    assert [variant.id for variant in ctl.mascot_variants("reefkit")] == ["reefkit/default"]
    assert not ctl.has_hidden_mascots("reefkit")
    assert not ctl.set_mascot("reefkit", "reefkit/neon")  # nothing declares it: refused
    assert ctl.view("reefkit") is None and "reefkit" not in {app.id for app in ctl.apps()}  # not an application


def test_a_free_variant_is_listed_a_locked_one_is_hidden_until_its_code_and_the_choice_is_kept(rifty):
    ctl = rifty()
    assert [v.id for v in ctl.mascot_variants("reefkit")] == ["reefkit/default", "reefkit/neon"]
    assert ctl.has_hidden_mascots("reefkit") and not ctl.set_mascot("reefkit", "reefkit/night")
    assert ctl.set_mascot("reefkit", "reefkit/neon") and ctl.launcher_mascot().id == "reefkit/neon"
    assert ctl.redeem("nuit").new
    assert [v.id for v in ctl.mascot_variants("reefkit")] == ["reefkit/default", "reefkit/neon", "reefkit/night"]
    assert not ctl.has_hidden_mascots("reefkit")
    assert ctl.set_mascot("reefkit", "reefkit/night")
    assert rifty().launcher_mascot().id == "reefkit/night"  # a restart keeps it
    assert ctl.set_mascot("reefkit", "reefkit/default")  # and the official one is always one choice away
    assert ctl.launcher_mascot().id == "reefkit/default" and "reefkit" not in ctl.state.state.mascots
    assert ctl.view("shrimpit").mascot_id == "shrimpit/default"  # no other mascot moved


def test_a_variant_that_disappears_gives_the_logo_back_to_the_official_mascot_and_returns_with_the_variant(rifty):
    ctl = rifty()
    ctl.set_mascot("reefkit", "reefkit/neon")
    changed = []
    ctl.launcher_mascot_changed.connect(lambda: changed.append(ctl.launcher_mascot().id))
    rifty.registry.write_text(registry(REWARDS[1:]), encoding="utf-8")
    ctl._reload_catalog()  # the registry no longer offers it
    assert changed == ["reefkit/default"] and ctl.state.state.mascots["reefkit"] == "reefkit/neon"
    rifty.registry.write_text(registry(REWARDS), encoding="utf-8")
    ctl._reload_catalog()
    assert changed == ["reefkit/default", "reefkit/neon"]  # the stored choice is used again


def test_the_logo_follows_the_choice_and_a_click_still_checks_for_updates(rifty, monkeypatch):
    ctl = rifty()
    window = MainWindow(ctl, QIcon())
    try:
        brand = window.sidebar.brand
        official = brand.pixmap().toImage()
        assert brand._variant == "reefkit/default"
        ctl.set_mascot("reefkit", "reefkit/neon")
        assert brand._variant == "reefkit/neon" and brand.pixmap().toImage() != official  # redrawn at once
        checks = []
        monkeypatch.setattr(ctl, "check_updates", lambda manual=True: checks.append(manual))
        brand.play()
        assert checks == [True]  # a variant without an animation of its own still spins, and still checks
        assert mascot_effects.interaction_for("reefkit/neon").effect == "spin"
        ctl.set_mascot("reefkit", None)
        assert brand._variant == "reefkit/default" and brand.pixmap().toImage() == official
    finally:
        window.close()


def test_a_remote_animation_declared_for_a_variant_of_the_logo_is_the_one_played(rifty):
    movie = Behaviour("reefkit/neon", "movie", (Clip("/tmp/x.webp", 100),))
    mascot_effects.set_remote_interactions({"reefkit/neon": movie})
    try:
        assert mascot_effects.interaction_for("reefkit/neon").effect == "movie"
        assert mascot_effects.interaction_for("reefkit/night").effect == "spin"  # never another variant's
        assert mascot_effects.interaction_for("reefkit/default").effect == "spin"
    finally:
        mascot_effects.set_remote_interactions({})


def test_the_settings_page_shows_the_mascot_and_opens_the_gallery(rifty, monkeypatch, qapp):
    ctl = rifty()
    page = SettingsPage(ctl)
    assert page.mascot_name.text() == "Rifty" and not page.mascot_picture.pixmap().isNull()
    opened = []

    def fake_exec(self):
        opened.append(self)
        self.picked = "reefkit/neon"
        self._apply()
        return MascotWindow.DialogCode.Accepted

    monkeypatch.setattr(MascotWindow, "exec", fake_exec)
    page.mascot_button.click()
    window = opened[0]
    assert set(window.cards) == {"reefkit/default", "reefkit/neon"} and window.apply_button.text() == "Appliquer"
    assert window.current == "reefkit/default"
    assert any("barre latérale" in label.text() for label in window.findChildren(QLabel))
    assert ctl.launcher_mascot().id == "reefkit/neon" and page.mascot_name.text() == "Rifty néon"
    mascot_window.choose(ctl, "nowhere")  # nobody owns it: nothing opens
    assert len(opened) == 1
    page.deleteLater()


def test_a_code_for_the_logos_mascot_offers_it_at_once_without_a_project_page(rifty, qapp):
    ctl = rifty()
    page = SettingsPage(ctl)
    result = ctl.redeem("nuit")
    row = page._reward_row(result.rewards[0])
    use = [button for button in row.findChildren(type(page.mascot_button)) if button.text() == "Utiliser maintenant"]
    assert len(use) == 1 and use[0].isEnabled()
    use[0].click()
    assert ctl.launcher_mascot().id == "reefkit/night" and use[0].text() == "Utilisée"
    card = UnlockCard(result.rewards[0], ctl.mascot_owner("reefkit"), None, project=False)
    assert card.cta.isHidden()  # ReefKit's mascot has no page to show
    card.deleteLater()
    page.deleteLater()
