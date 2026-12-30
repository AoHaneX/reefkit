"""Secrets du récif: codes, rewards, hidden applications, mascot variants and the signed manifest. Fictive data only
(``reef-ghost``, ``BOO``): the tests never depend on a production code, except the four shipped ones."""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import date

import pytest

from reefkit_launcher.core import mascots, reef_secrets, remote_catalog
from reefkit_launcher.core.catalog import parse_catalog
from reefkit_launcher.core.detection import Probes
from reefkit_launcher.core.github import API
from reefkit_launcher.core.reef_secrets import INVALID, KNOWN, NEW, SecretBook, SecretsError, parse_secrets
from reefkit_launcher.core.remote_catalog import CatalogStore
from reefkit_launcher.core.storage import Settings, StateStore
from reefkit_launcher.paths import AppPaths, asset, bundled_secrets
from reefkit_launcher.ui import controller as controller_module
from reefkit_launcher.ui.controller import Controller
from tests.conftest import CATALOG_DATA, response
from tests.test_remote_catalog import ASSETS, OFFICIAL, PUBLIC, png, remote_data, serve, signature_file
from tests.test_ui_controller import MANTA, cleanup_qt_objects, wait_until  # noqa: F401  (autouse fixture)

SHIPPED = json.loads(bundled_secrets().read_text(encoding="utf-8"))
GHOST = {
    "id": "reef-ghost",
    "displayName": "Reef Ghost",
    "description": "Application cachée fictive, réservée aux tests.",
    "status": "planned",
    "developmentBuilds": False,
}


def manifest(**changes) -> dict:
    data = {
        "secretsVersion": 1,
        "updated": "2026-12-27",
        "revision": 0,
        "applications": [GHOST],
        "rewards": [
            {"id": "application:reef-ghost"},
            {"id": "mascot:shrimpit/neon", "name": "Shrimpy néon", "icon": "shrimpit-fried.png"},
            {"id": "mascot:narwhave/neon", "name": "Narwhave néon", "icon": "shrimpit-golden.png"},
            {"id": "mascot:octotap/open", "name": "OctoTap offert", "icon": "shrimpit-skeleton.png", "free": True},
        ],
        "codes": {
            "BOO": ["application:reef-ghost", "mascot:shrimpit/neon"],
            "neon": ["mascot:narwhave/neon"],
        },
    }
    return {**data, **changes}


def book(**changes) -> SecretBook:
    return parse_secrets(manifest(**changes))


def catalog():
    return parse_catalog(copy.deepcopy(CATALOG_DATA))


# --- codes (no Qt) -----------------------------------------------------------------------------------------


def test_the_four_shipped_codes_unlock_their_own_shrimpit_mascot():
    shipped = parse_secrets(SHIPPED)
    expected = {
        "404": "shrimpit/missingno",
        "FRIED": "shrimpit/fried",
        "HALLOWEEN": "shrimpit/skeleton",
        "GOLDEN": "shrimpit/golden",
    }
    assert set(shipped.codes) == {code.casefold() for code in [*expected, "VAGUE"]}
    for code, variant in expected.items():
        result = reef_secrets.redeem(shipped, code, set())
        assert result.status == NEW and [r.variant_id for r in result.new] == [variant]
        assert asset("apps", result.new[0].icon).is_file()


def test_the_shipped_code_vague_reveals_the_hidden_seav_and_nothing_before():
    shipped = parse_secrets(SHIPPED)
    assert set(shipped.applications) == {"seav"}
    base = parse_catalog(copy.deepcopy(CATALOG_DATA))
    assert "seav" not in {a.id for a in reef_secrets.with_unlocked(base, shipped, set()).applications}
    result = reef_secrets.redeem(shipped, " vague ", set())
    assert result.status == NEW and [r.id for r in result.new] == ["application:seav"]
    unlocked = reef_secrets.with_unlocked(base, shipped, {r.id for r in result.new})
    seav = unlocked.get("seav")
    assert seav.display_name == "SeaV" and seav.repository == "AoHaneX/seav" and seav.published
    assert asset("apps", seav.icon).is_file()


def test_a_code_ignores_case_and_surrounding_spaces_and_never_adds_twice():
    secrets = book()
    first = reef_secrets.redeem(secrets, "  Neon \n", set())
    assert first.status == NEW and [r.id for r in first.new] == ["mascot:narwhave/neon"]
    again = reef_secrets.redeem(secrets, "NEON", {r.id for r in first.new})
    assert again.status == KNOWN and again.new == () and again.rewards == first.rewards


def test_an_unknown_code_changes_nothing_and_a_code_may_grant_several_rewards():
    secrets = book()
    assert reef_secrets.redeem(secrets, "nope", set()).status == INVALID
    assert reef_secrets.redeem(secrets, "", set()).status == INVALID
    several = reef_secrets.redeem(secrets, "boo", {"mascot:shrimpit/neon"})  # one of the two was already unlocked
    assert several.status == NEW and [r.id for r in several.new] == ["application:reef-ghost"]
    assert len(several.rewards) == 2


@pytest.mark.parametrize(
    "bad",
    [
        {"secretsVersion": 2},
        {"updated": "yesterday"},
        {"rewards": [{"id": "mascot:shrimpit/default", "name": "x", "icon": "a.png"}]},  # default is the official one
        {"rewards": [{"id": "mascot:shrimpit/neon", "name": "x", "icon": "../a.png"}]},
        {"rewards": [{"id": "application:nowhere"}]},
        {"codes": {"A": ["application:reef-ghost"], "a": ["application:reef-ghost"]}},  # same code twice
        {"codes": {"X": ["mascot:shrimpit/unknown"]}},
        {"codes": {"X" * 41: ["application:reef-ghost"]}},
        {"updated": "2026-13-45"},  # not a real date
        {"rewards": [{"id": "mascot:shrimpit/neon\n", "name": "x", "icon": "a.png"}]},  # no trailing line break
        {"rewards": [{"id": "mascot:shrimpit/neon", "name": "x", "icon": "a.png\n"}]},
        {"icons": {f"p{n}.png": {"sha256": "0" * 64, "size": 1} for n in range(201)}},  # a picture each to download
        {"officialNames": {f"app-{n}": "Nom" for n in range(201)}},
    ],
)
def test_a_broken_manifest_is_refused_whole(bad):
    with pytest.raises(SecretsError):
        parse_secrets(manifest(**bad))


def test_two_hidden_applications_cannot_share_an_executable_or_an_installer_id():
    first = {**copy.deepcopy(CATALOG_DATA["applications"][0]), "id": "reef-ghost"}
    second = {**first, "id": "reef-ghost-two"}
    with pytest.raises(SecretsError):
        parse_secrets(manifest(applications=[first, second], rewards=[{"id": "application:reef-ghost"}], codes={}))


def test_a_reward_kind_of_a_newer_reefkit_is_ignored_not_fatal():
    secrets = book(
        rewards=[*manifest()["rewards"], {"id": "badge:gold", "name": "Futur"}],
        codes={**manifest()["codes"], "future": ["badge:gold"]},
    )
    assert "future" not in secrets.codes and "boo" in secrets.codes


def test_a_newer_registry_completes_the_older_one_and_never_removes_anything():
    older = book()
    newer = book(
        revision=1,
        applications=[],
        rewards=[{"id": "mascot:shrimpit/neon", "name": "Néon v2", "icon": "shrimpit-fried.png"}],
        codes={"extra": ["mascot:shrimpit/neon"]},
    )
    merged = older.merged(newer)
    assert merged.rewards["mascot:shrimpit/neon"].name == "Néon v2"  # the newer one wins on the same id
    assert "boo" in merged.codes and "extra" in merged.codes and "reef-ghost" in merged.applications
    assert merged.order == newer.order
    assert newer.merged(older).order == newer.order  # an older manifest never makes the registry look older


# --- hidden applications (no Qt) ---------------------------------------------------------------------------


def test_a_hidden_application_only_exists_once_unlocked_and_never_twice():
    secrets, base = book(), catalog()
    assert "reef-ghost" not in {a.id for a in reef_secrets.with_unlocked(base, secrets, set()).applications}
    unlocked = reef_secrets.with_unlocked(base, secrets, {"application:reef-ghost"})
    assert [a.id for a in unlocked.applications][-1] == "reef-ghost" and len(unlocked.applications) == len(
        base.applications
    ) + 1
    public = base.applications[0].id  # a hidden application that went public is left to the catalogue
    gone_public = book(applications=[{**GHOST, "id": public}], rewards=[{"id": f"application:{public}"}], codes={})
    same = reef_secrets.with_unlocked(base, gone_public, {f"application:{public}"})
    assert same.applications == base.applications


def test_a_hidden_application_cannot_take_the_executable_of_a_listed_one():
    clone = {**copy.deepcopy(CATALOG_DATA["applications"][0]), "id": "reef-ghost"}  # same ShrimpIt.exe and AppId
    clash = book(applications=[clone])
    result = reef_secrets.with_unlocked(catalog(), clash, {"application:reef-ghost"})
    assert "reef-ghost" not in {a.id for a in result.applications}


CARD = {"title": "Néon", "description": "Brille dans le noir.", "rarity": "epic", "collection": "Originale"}


def with_card(card: dict) -> SecretBook:
    rewards = [{"id": "mascot:shrimpit/neon", "name": "Shrimpy néon", "icon": "shrimpit-fried.png", "card": card}]
    return parse_secrets(manifest(applications=[], rewards=rewards, codes={"neon": ["mascot:shrimpit/neon"]}))


def test_a_mascot_card_is_validated_and_optional():
    card = with_card({**CARD, "color": "#F97920", "image": "skeleton.png"}).rewards["mascot:shrimpit/neon"].card
    assert (card.title, card.rarity, card.color, card.image) == ("Néon", "epic", "#F97920", "skeleton.png")
    assert book().rewards["mascot:shrimpit/neon"].card is None  # a mascot without a card is fine
    for bad in (
        {**CARD, "rarity": "mythic"},
        {**CARD, "color": "red"},
        {**CARD, "color": "#12345"},
        {**CARD, "image": "../x.png"},
        {**CARD, "title": ""},
        {**CARD, "description": "x" * 201},
        "text",
    ):
        with pytest.raises(SecretsError):
            with_card(bad)


def test_the_four_shipped_cards_have_their_picture_and_a_rarity_the_interface_knows():
    from reefkit_launcher.ui.unlock_card import RARITIES

    assert set(RARITIES) == set(reef_secrets.RARITIES)
    shipped = [r for r in parse_secrets(SHIPPED).rewards.values() if r.kind == "mascot"]
    assert asset("cards", "card-background.jpg").is_file() and len(shipped) == 4
    for reward in shipped:
        assert reward.card and reward.card.description and reward.card.rarity in RARITIES, reward.id
        assert asset("cards", reward.card.image).is_file(), reward.id


# --- mascot variants (no Qt) -------------------------------------------------------------------------------


def test_variants_start_with_the_official_mascot_and_hide_what_is_locked():
    secrets = book()
    shrimp = catalog().get("shrimpit")
    assert [v.id for v in mascots.variants(shrimp, secrets, set())] == ["shrimpit/default"]
    assert mascots.has_hidden(shrimp, secrets, set())
    both = mascots.variants(shrimp, secrets, {"mascot:shrimpit/neon"})
    assert [v.id for v in both] == ["shrimpit/default", "shrimpit/neon"] and both[0].official
    assert not mascots.has_hidden(shrimp, secrets, {"mascot:shrimpit/neon"})
    free = catalog().get("octotap")  # a free variant is offered without any code and is no secret
    assert [v.id for v in mascots.variants(free, secrets, set())] == ["octotap/default", "octotap/open"]
    assert not mascots.has_hidden(free, secrets, set())


def test_an_unavailable_choice_falls_back_to_the_official_mascot():
    secrets, shrimp = book(), catalog().get("shrimpit")
    unlocked = {"mascot:shrimpit/neon"}
    assert mascots.selected(shrimp, secrets, unlocked, "shrimpit/neon").id == "shrimpit/neon"
    for choice in (None, "shrimpit/golden", "narwhave/neon", "garbage"):
        assert mascots.selected(shrimp, secrets, unlocked, choice).official
    assert mascots.selected(shrimp, secrets, set(), "shrimpit/neon").official


def test_every_shipped_mascot_picture_exists_and_is_a_png():
    for reward in parse_secrets(SHIPPED).rewards.values():
        raw = asset("apps", reward.icon).read_bytes()
        assert raw.startswith(b"\x89PNG\r\n\x1a\n") and len(raw) < 100_000, reward.id


# --- persistence (no Qt) -----------------------------------------------------------------------------------


def test_unlocks_and_choices_survive_a_reload_and_an_old_state_file_still_loads(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"installed": {}, "postponed": {"shrimpit": "1.0.0"}}), encoding="utf-8")  # old file
    store = StateStore(path)
    assert store.state.unlocked == {} and store.state.mascots == {}
    store.mark("unlocked", "mascot:shrimpit/fried", "2026-12-27")
    store.mark("mascots", "shrimpit", "shrimpit/fried")
    again = StateStore(path).state
    assert again.unlocked == {"mascot:shrimpit/fried": "2026-12-27"} and again.mascots == {"shrimpit": "shrimpit/fried"}
    assert again.postponed == {"shrimpit": "1.0.0"}
    store.mark("mascots", "shrimpit", None)
    assert StateStore(path).state.mascots == {}


# --- controller ----------------------------------------------------------------------------------------------


@pytest.fixture
def make(qapp, tmp_path, transport, monkeypatch):
    """Controllers on one home folder (a restart is a second controller); the registry is ``manifest()``."""
    secrets = tmp_path / "secrets.json"
    secrets.write_text(json.dumps(manifest()), encoding="utf-8")
    monkeypatch.setattr(controller_module, "bundled_secrets", lambda: secrets)
    monkeypatch.setattr(controller_module.windows, "get_run_entry", lambda name: None)
    probes = Probes(uninstall_entries=lambda a, k: [], file_version=lambda p: None, expand=lambda p: "Z:/none")
    paths = AppPaths(tmp_path / "home")
    paths.ensure()
    transport.routes[MANTA] = response(404, {"message": "Not Found"})
    started = []

    def build() -> Controller:
        controller = Controller(paths, Settings(), transport, probes)
        started.append(controller)
        return controller

    build.registry = secrets
    yield build
    for controller in started:
        controller.shutdown()
        controller.runner._graveyard.clear()
        controller.deleteLater()
    qapp.processEvents()


def test_a_hidden_application_is_nowhere_before_its_code_then_works_normally(make):
    ctl = make()
    ids = lambda: [a.id for a in ctl.apps()]  # noqa: E731
    assert "reef-ghost" not in ids() and ctl.view("reef-ghost") is None and "reef-ghost" not in ctl.views
    announced = []
    ctl.catalog_changed.connect(lambda: announced.append(1))
    result = ctl.redeem("boo")
    assert result.status == NEW and announced and "reef-ghost" in ids()
    view = ctl.view("reef-ghost")
    assert view is not None and view.status.name == "PLANNED"
    wait_until(lambda: not ctl.checking)
    assert "reef-ghost" in ids()  # a catalogue refresh keeps it
    assert ctl.redeem("BOO").status == KNOWN and ids().count("reef-ghost") == 1


def ghost_app() -> dict:
    """A hidden application with a public repository: a copy of a shipped entry with its own identity."""
    data = json.dumps(CATALOG_DATA["applications"][0])
    for old, new in (("shrimpit", "reef-ghost"), ("Shrimp-it", "reef-ghost"), ("ShrimpIt", "ReefGhost")):
        data = data.replace(old, new)
    data = data.replace("4EA00032-3707-4362-B2D3-699D21C4FA44", "4EA00032-3707-4362-B2D3-699D21C4FA45")
    return {**json.loads(data), "displayName": "Reef Ghost", "portfolioPage": None}


GHOST_RELEASES = f"{API}/repos/AoHaneX/reef-ghost/releases/latest"


def asked(transport) -> bool:
    return any(url == GHOST_RELEASES for url, _ in transport.calls)


def test_an_unlocked_hidden_application_is_asked_about_its_releases_like_any_other(make, transport):
    make.registry.write_text(json.dumps(manifest(applications=[ghost_app()])), encoding="utf-8")
    ctl = make()
    ctl.check_updates(manual=False)
    wait_until(lambda: not ctl.checking)
    assert not asked(transport)  # locked: nobody knows it exists, nothing is requested for it
    ctl.redeem("boo")
    wait_until(lambda: asked(transport) and not ctl.checking)
    assert ctl.view("reef-ghost").app.public_downloads and "reef-ghost" in ctl.views


def test_an_unlock_during_a_running_check_gets_its_own_check_afterwards(make, transport):
    make.registry.write_text(json.dumps(manifest(applications=[ghost_app()])), encoding="utf-8")
    ctl = make()
    ctl.check_updates(manual=False)
    assert ctl.checking
    ctl.redeem("boo")  # that running check was started without it
    wait_until(lambda: asked(transport) and not ctl.checking)


def test_an_unlock_survives_a_restart_and_a_settings_reset(make):
    ctl = make()
    ctl.redeem("boo")
    ctl.set_mascot("shrimpit", "shrimpit/neon")
    ctl.reset_settings()
    restarted = make()
    assert "reef-ghost" in [a.id for a in restarted.apps()]
    assert restarted.view("shrimpit").mascot_id == "shrimpit/neon"
    assert set(restarted.state.state.unlocked) == {"application:reef-ghost", "mascot:shrimpit/neon"}


def test_an_unknown_code_unlocks_nothing_and_writes_nothing(make):
    ctl = make()
    before = ctl.paths.state_file.read_text(encoding="utf-8") if ctl.paths.state_file.is_file() else ""
    assert ctl.redeem("nope").status == INVALID
    after = ctl.paths.state_file.read_text(encoding="utf-8") if ctl.paths.state_file.is_file() else ""
    assert before == after and ctl.state.state.unlocked == {}


def test_each_application_has_its_own_choice_and_only_available_variants_can_be_picked(make):
    ctl = make()
    assert not ctl.set_mascot("shrimpit", "shrimpit/neon")  # still locked
    assert ctl.view("shrimpit").mascot_id == "shrimpit/default"
    ctl.redeem("boo")
    ctl.redeem("neon")
    assert ctl.set_mascot("shrimpit", "shrimpit/neon") and ctl.set_mascot("narwhave", "narwhave/neon")
    assert not ctl.set_mascot("narwhave", "shrimpit/neon")  # another application's variant
    assert not ctl.set_mascot("nowhere", None)
    assert ctl.view("shrimpit").mascot_id == "shrimpit/neon" and ctl.view("narwhave").mascot_id == "narwhave/neon"
    assert ctl.view("octotap").mascot_id == "octotap/default"  # untouched
    assert ctl.set_mascot("shrimpit", "shrimpit/default")
    assert ctl.view("shrimpit").mascot_id == "shrimpit/default" and ctl.view("narwhave").mascot_id == "narwhave/neon"
    assert "shrimpit" not in ctl.state.state.mascots  # the official mascot is "no choice", not a stored value


def test_a_mascot_change_refreshes_the_views_of_that_application_only(make):
    ctl = make()
    ctl.redeem("boo")
    changed = []
    ctl.view_changed.connect(changed.append)
    ctl.set_mascot("shrimpit", "shrimpit/neon")
    assert changed == ["shrimpit"] and ctl.view("shrimpit").mascot_icon == "shrimpit-fried.png"


def test_a_variant_that_disappears_falls_back_but_the_choice_is_kept_for_its_return(make):
    ctl = make()
    ctl.redeem("boo")
    ctl.set_mascot("shrimpit", "shrimpit/neon")
    without = manifest(
        rewards=manifest()["rewards"][:1] + manifest()["rewards"][2:], codes={"neon": ["mascot:narwhave/neon"]}
    )
    make.registry.write_text(json.dumps(without), encoding="utf-8")
    ctl._reload_catalog()
    assert ctl.view("shrimpit").mascot_id == "shrimpit/default"  # nothing to show, no crash
    assert ctl.state.state.mascots == {"shrimpit": "shrimpit/neon"}
    make.registry.write_text(json.dumps(manifest()), encoding="utf-8")
    ctl._reload_catalog()
    assert ctl.view("shrimpit").mascot_id == "shrimpit/neon"


def test_a_missing_variant_picture_never_breaks_the_drawing(qapp):
    from reefkit_launcher.ui.widgets import app_pixmap

    app = catalog().get("shrimpit")
    official = app_pixmap(app, 64)
    assert not app_pixmap(app, 64, icon="does-not-exist.png").isNull()
    assert app_pixmap(app, 64, icon="does-not-exist.png").toImage() == official.toImage()  # back to the official


# --- the card shown at unlock ---------------------------------------------------------------------------------


def shipped_card(variant: str, app_id: str = "shrimpit"):
    from reefkit_launcher.ui.unlock_card import UnlockCard

    reward = parse_secrets(SHIPPED).rewards[f"mascot:shrimpit/{variant}"]
    card = UnlockCard(reward, catalog().get(app_id))
    card.requested = []
    card.project_requested.connect(card.requested.append)
    return card


def test_the_card_says_what_the_portfolio_card_says_and_leads_to_the_project_in_reefkit(qapp):
    from PySide6.QtWidgets import QLabel

    card = shipped_card("golden")
    card.show()
    texts = {label.objectName(): label.text() for label in card.findChildren(QLabel)}
    assert texts["cardBrand"] == "SHRIMPY COLLECTOR" and texts["cardTitle"] == "Golden Shrimpy"
    assert texts["cardDescription"] == "« Brille même quand le mode sombre est activé. »"
    assert texts["cardRarity"] == "Légendaire" and texts["cardCollection"] == "Collection Originale"
    assert card.color == "#ffe17a" and card.cta.text() == "Voir le projet" and card.cta.isVisible()
    card.cta.click()
    assert card.requested == ["shrimpit"] and not card.isVisible()  # the application's page in ReefKit, not a link


def test_every_card_has_the_same_button_and_a_variant_keeps_its_own_color(qapp):
    fried = shipped_card("fried")
    assert fried.color == "#F97920" and fried.rarity == "unique"
    other = shipped_card("fried", "future-app")  # an application with no page on the portfolio has one in ReefKit
    other.show()
    assert other.cta.isVisible() and other.cta.text() == "Voir le projet"
    other.cta.click()
    assert other.requested == ["future-app"]


def test_the_card_closes_without_going_anywhere(qapp):
    card = shipped_card("skeleton")
    card.show()
    card.close_button.click()
    assert not card.isVisible() and card.requested == []


def test_unlocking_a_mascot_opens_its_card_and_a_repeated_code_does_not(make):
    from PySide6.QtWidgets import QWidget

    from reefkit_launcher.ui.settings_page import SettingsPage
    from reefkit_launcher.ui.unlock_card import UnlockCard

    ctl = make()
    ctl.secrets = parse_secrets(SHIPPED)
    host = QWidget()
    page = SettingsPage(ctl, host)
    shown = lambda: [c for c in host.findChildren(UnlockCard) if c.isVisible()]  # noqa: E731
    page.secret_code.setText("nope")
    page._redeem()
    assert shown() == []
    page.secret_code.setText(" golden ")
    page._redeem()
    assert len(shown()) == 1
    shown()[0].reject()
    page.secret_code.setText("GOLDEN")
    page._redeem()
    assert shown() == [] and "Déjà débloqué" in page.secret_message.text()


def test_two_mascots_unlocked_by_one_code_show_their_cards_one_after_the_other(make):
    from PySide6.QtWidgets import QWidget

    from reefkit_launcher.ui.settings_page import SettingsPage
    from reefkit_launcher.ui.unlock_card import UnlockCard

    rewards = [
        {"id": "mascot:shrimpit/neon", "name": "A", "icon": "shrimpit-fried.png", "card": CARD},
        {"id": "mascot:narwhave/neon", "name": "B", "icon": "shrimpit-golden.png", "card": {**CARD, "title": "Deux"}},
    ]
    data = manifest(applications=[], rewards=rewards, codes={"duo": [r["id"] for r in rewards]})
    make.registry.write_text(json.dumps(data), encoding="utf-8")
    ctl = make()
    host = QWidget()
    page = SettingsPage(ctl, host)
    shown = lambda: [c for c in host.findChildren(UnlockCard) if c.isVisible()]  # noqa: E731
    page.secret_code.setText("duo")
    page._redeem()
    assert len(shown()) == 1
    shown()[0].reject()
    assert len(shown()) == 1  # the second one follows
    shown()[0].reject()
    assert shown() == []


def test_the_project_button_opens_the_application_page_and_drops_the_cards_still_waiting(make):
    from PySide6.QtWidgets import QWidget

    from reefkit_launcher.ui.settings_page import SettingsPage
    from reefkit_launcher.ui.unlock_card import UnlockCard

    rewards = [
        {"id": "mascot:shrimpit/neon", "name": "A", "icon": "shrimpit-fried.png", "card": CARD},
        {"id": "mascot:narwhave/neon", "name": "B", "icon": "shrimpit-golden.png", "card": CARD},
    ]
    data = manifest(applications=[], rewards=rewards, codes={"duo": [r["id"] for r in rewards]})
    make.registry.write_text(json.dumps(data), encoding="utf-8")
    host = QWidget()
    page = SettingsPage(make(), host)
    opened = []
    page.open_app.connect(opened.append)
    page.secret_code.setText("duo")
    page._redeem()
    [first] = [c for c in host.findChildren(UnlockCard) if c.isVisible()]
    first.cta.click()
    assert opened == ["shrimpit"]
    assert [c for c in host.findChildren(UnlockCard) if c.isVisible()] == []  # the second card did not follow


def test_in_the_real_window_the_project_button_lands_on_the_application_page(make):
    from PySide6.QtGui import QIcon

    from reefkit_launcher.ui.main_window import MainWindow
    from reefkit_launcher.ui.navigation import Route
    from reefkit_launcher.ui.unlock_card import UnlockCard

    ctl = make()
    ctl.secrets = parse_secrets(SHIPPED)
    window = MainWindow(ctl, QIcon())
    window.go(Route.settings())
    window.settings_page.secret_code.setText("golden")
    window.settings_page._redeem()
    [card] = [c for c in window.findChildren(UnlockCard) if c.isVisible()]
    card.cta.click()
    assert window.stack.currentWidget() is window.app_page and window.app_page.app_id == "shrimpit"
    window.close()


# --- signed manifest (CatalogStore) --------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def trusted_key(monkeypatch):
    monkeypatch.setattr(remote_catalog, "TRUSTED_KEYS", {"test": PUBLIC.hex()})


@pytest.fixture
def store(tmp_path):
    bundled = tmp_path / "bundled.json"
    bundled.write_text(json.dumps(CATALOG_DATA), encoding="utf-8")
    registry = tmp_path / "secrets.json"
    registry.write_text(json.dumps(manifest(revision=1)), encoding="utf-8")
    return CatalogStore(bundled, tmp_path / "cache", OFFICIAL, today=lambda: date(2099, 6, 1), secrets_path=registry)


SECRETS_URL = remote_catalog.OFFICIAL_CATALOG_URL.rsplit("/", 1)[0] + "/secrets.json"


def publish(transport, data: dict, *, sig=None) -> bytes:
    body = json.dumps(data).encode()
    transport.routes[SECRETS_URL] = response(200, body)
    transport.routes[SECRETS_URL + ".sig"] = response(200, signature_file(body) if sig is None else sig)
    return body


def newer(**changes) -> dict:
    extra = {"id": "mascot:shrimpit/remote", "name": "Shrimpy distant", "icon": "remote.png"}
    data = manifest(
        revision=2, rewards=[*manifest()["rewards"], extra], codes={**manifest()["codes"], "far": [extra["id"]]}
    )
    return {**data, **changes}


def test_a_signed_manifest_completes_the_bundled_one_and_is_cached_for_offline_use(store, transport):
    raw = png()
    data = newer(icons={"remote.png": {"sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw)}})
    publish(transport, data)
    serve(transport, remote_data(CATALOG_DATA, updated="2099-01-01"))  # icons are fetched along a good refresh
    transport.routes[ASSETS + "remote.png"] = response(200, raw)
    outcome = store.refresh(transport)
    assert outcome.secrets.source == "remote" and "far" in outcome.secrets.codes and "boo" in outcome.secrets.codes
    assert (store.icons_dir / "remote.png").read_bytes() == raw  # its picture came with it, verified
    offline = store.load_secrets()  # next launch, no network
    assert offline.source == "cache" and "far" in offline.codes and offline.revision == 2


def test_the_pictures_of_a_signed_manifest_come_even_when_the_catalogue_is_refused(store, transport):
    raw = png()
    publish(transport, newer(icons={"remote.png": {"sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw)}}))
    serve(transport, {**remote_data(CATALOG_DATA, updated="2099-01-01"), "minLauncherVersion": "99.0.0"})
    transport.routes[ASSETS + "remote.png"] = response(200, raw)
    outcome = store.refresh(transport)
    assert outcome.catalog.source != "remote" and outcome.error  # a catalogue for a newer launcher: kept out
    assert outcome.secrets.source == "remote" and outcome.changed
    assert (store.icons_dir / "remote.png").read_bytes() == raw  # but the manifest's mascot is not left without it


@pytest.mark.parametrize(
    ("problem", "kwargs"),
    [
        ("bad signature", {"sig": signature_file(b"something else")}),
        ("older", {"data": newer(revision=0, updated="2026-01-01")}),
        ("future", {"data": newer(updated="2100-01-01")}),
        ("too recent a launcher", {"data": newer(minLauncherVersion="99.0.0")}),
        ("broken", {"data": newer(codes={"x": ["mascot:shrimpit/missing"]})}),
    ],
)
def test_a_manifest_that_is_not_trusted_leaves_the_known_registry_alone(store, transport, problem, kwargs):
    publish(transport, kwargs.get("data", newer()), sig=kwargs.get("sig"))
    transport.routes[remote_catalog.OFFICIAL_CATALOG_URL] = response(404)
    outcome = store.refresh(transport)
    assert "far" not in outcome.secrets.codes and outcome.secrets.revision == 1, problem
    assert not store.secrets_path.exists() and "boo" in store.load_secrets().codes


def test_a_signed_manifest_may_only_add_codes_for_rewards_the_launcher_already_knows(store, transport):
    publish(transport, manifest(revision=2, applications=[], rewards=[], codes={"again": ["mascot:shrimpit/neon"]}))
    transport.routes[remote_catalog.OFFICIAL_CATALOG_URL] = response(404)
    outcome = store.refresh(transport)
    assert outcome.secrets.source == "remote" and outcome.secrets.codes["again"] == ("mascot:shrimpit/neon",)
    assert store.load_secrets().codes["again"] == ("mascot:shrimpit/neon",)  # and still valid from the cache
    publish(transport, manifest(revision=3, applications=[], rewards=[], codes={"x": ["mascot:shrimpit/nowhere"]}))
    assert store.refresh(transport).secrets.revision == 2  # a code for a reward nobody defines: refused whole


def test_a_manifest_stands_by_itself_and_cannot_lean_on_the_previous_signed_one(store, transport):
    publish(transport, newer())
    transport.routes[remote_catalog.OFFICIAL_CATALOG_URL] = response(404)
    assert store.refresh(transport).secrets.revision == 2
    # Revision 3 only adds a code for the reward revision 2 defined: it would be refused at the next start (the cache
    # is read against the bundled registry), so it is refused now, and both moments agree.
    publish(transport, manifest(revision=3, applications=[], rewards=[], codes={"late": ["mascot:shrimpit/remote"]}))
    outcome = store.refresh(transport)
    assert outcome.secrets.revision == 2 and "late" not in outcome.secrets.codes and "far" in outcome.secrets.codes
    assert store.load_secrets().revision == 2 and "far" in store.load_secrets().codes
    publish(transport, newer(revision=3, codes={"late": ["mascot:shrimpit/remote"]}))  # complete: accepted
    assert store.refresh(transport).secrets.revision == 3 and store.load_secrets().revision == 3


def test_nothing_published_keeps_the_bundled_registry_and_an_altered_cache_is_dropped(store, transport):
    transport.routes[SECRETS_URL] = response(404)
    transport.routes[remote_catalog.OFFICIAL_CATALOG_URL] = response(404)
    assert store.refresh(transport).secrets.source == "bundled"
    publish(transport, newer())
    store.refresh(transport)
    assert "far" in store.load_secrets().codes
    store.secrets_path.write_text(json.dumps(newer(codes={"evil": ["mascot:shrimpit/remote"]})), encoding="utf-8")
    assert "evil" not in store.load_secrets().codes and "far" not in store.load_secrets().codes
    assert "boo" in store.load_secrets().codes  # never less than the bundled registry


def test_a_custom_catalogue_never_brings_a_secrets_manifest(store, transport):
    url = "https://raw.githubusercontent.com/AoHaneX/other/main/catalog.json"
    custom = CatalogStore(
        store.bundled_path,
        store.dir.parent,
        remote_catalog.CatalogSource(url, False),
        secrets_path=store.secrets_bundled,
    )
    publish(transport, newer())
    custom.refresh(transport)
    assert all(not call.endswith("/secrets.json") or "other" not in call for call, _ in transport.calls)
    assert "far" not in custom.load_secrets().codes
