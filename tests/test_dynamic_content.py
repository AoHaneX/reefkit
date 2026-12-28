"""The 1.4.0 promise: what ReefKit shows can change with signed files only, never with a new launcher release.

One scenario through the real controller and the three signed manifests (``catalog.json``, ``secrets.json``,
``animations.json``): an application, a description, mascot variants of an application and of ReefKit's own logo
(Rift), a code, a hidden application, an animation with its sound, then a change of each. The engine limits
(effects, validation, signature) are tested next to their code; this only proves the pieces work together.
"""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import date

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QWidget

from reefkit_launcher.core.animations import Behaviour
from reefkit_launcher.core.remote_catalog import OFFICIAL_CATALOG_URL, CatalogStore, RefreshOutcome
from reefkit_launcher.core.storage import Settings
from reefkit_launcher.ui import mascot_effects, widgets
from reefkit_launcher.ui.controller import Controller
from reefkit_launcher.ui.mascot_effects import MascotLabel
from tests.conftest import response
from tests.test_animations import manifest as animations_manifest
from tests.test_animations import publish_animations, wav, webp
from tests.test_remote_catalog import ASSETS, png, signature_file
from tests.test_secrets import GHOST
from tests.test_ui_controller import check, ctl, signed, wait_until  # noqa: F401  (fixtures)

SECRETS_URL = OFFICIAL_CATALOG_URL.rsplit("/", 1)[0] + "/secrets.json"
TODAY = date.today().isoformat()


@pytest.fixture(autouse=True)
def no_remote_interactions():
    yield
    mascot_effects.set_remote_interactions({})


def publish_secrets(transport, revision: int, pictures: dict[str, bytes]) -> None:
    data = {
        "secretsVersion": 1,
        "updated": TODAY,
        "revision": revision,
        "icons": {
            name: {"sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw)} for name, raw in pictures.items()
        },
        "applications": [GHOST],
        "rewards": [
            {"id": "mascot:reefkit/coral", "name": "Rift corail", "icon": "rift-coral.png", "free": True},
            {"id": "mascot:reefkit/abyss", "name": "Rift des abysses", "icon": "rift-abyss.png"},
            {"id": "application:reef-ghost"},
        ],
        "codes": {"plongee": ["mascot:reefkit/abyss", "application:reef-ghost"]},
    }
    body = json.dumps(data).encode()
    transport.routes[SECRETS_URL] = response(200, body)
    transport.routes[SECRETS_URL + ".sig"] = response(200, signature_file(body))
    for name, raw in pictures.items():
        transport.routes[ASSETS + name] = response(200, raw)


def publish_catalog(transport, remote, catalog_data, *, revision: int, mascot: bytes, etag: str) -> None:
    data = remote.remote_data(catalog_data, revision=revision, apps=[remote.NEW_APP], icons={"new-app.png": mascot})
    shrimp = next(app for app in data["applications"] if app["id"] == "shrimpit")
    shrimp["description"] = f"Description publiée à la révision {revision}."
    shrimp["features"] = ["Compresser des images", "Convertir en WebP"]
    remote.serve(transport, data, etag=etag, icons={"new-app.png": mascot})


def test_content_is_added_then_changed_without_a_launcher_release(ctl, transport, signed, catalog_data):  # noqa: F811
    coral, abyss = png(16, 16), png(24, 24)
    files = {"coral.webp": webp(), "pop.wav": wav()}
    behaviour = {
        "reefkit/coral": {"effect": "movie", "movies": [{"file": "coral.webp", "ms": 2000}], "sound": "pop.wav"}
    }
    assert ctl.view("new-app") is None and [v.id for v in ctl.mascot_variants("reefkit")] == ["reefkit/default"]

    publish_catalog(transport, signed, catalog_data, revision=1, mascot=png(), etag='"e1"')
    publish_secrets(transport, 1, {"rift-coral.png": coral, "rift-abyss.png": abyss})
    publish_animations(transport, animations_manifest(files, behaviour), files)
    check(ctl)

    # an application, a description and its features
    assert ctl.view("new-app").app.display_name == "New App"
    shrimp = ctl.view("shrimpit").app
    assert shrimp.description.endswith("révision 1.") and shrimp.features == (
        "Compresser des images",
        "Convertir en WebP",
    )
    # a free Rift variant now, another one behind its code, with the application that code reveals
    assert [v.id for v in ctl.mascot_variants("reefkit")] == ["reefkit/default", "reefkit/coral"]
    assert ctl.has_hidden_mascots("reefkit") and ctl.view("reef-ghost") is None
    assert ctl.set_mascot("reefkit", "reefkit/coral") and widgets.icon_image("rift-coral.png") is not None
    # a movie and its sound for that variant
    own = mascot_effects.interaction_for("reefkit/coral")
    assert own.effect == "movie" and own.movies[0][0].endswith("coral.webp") and own.sound.endswith("pop.wav")
    assert mascot_effects.interaction_for("reefkit/default").effect == "spin"  # the official one is untouched
    assert ctl.redeem("plongee").new
    wait_until(lambda: not ctl.checking)
    assert ctl.view("reef-ghost") is not None and not ctl.has_hidden_mascots("reefkit")
    assert [v.id for v in ctl.mascot_variants("reefkit")][-1] == "reefkit/abyss"

    # it all survives a restart with no network
    transport.routes.clear()
    again = Controller(ctl.paths, Settings.load(ctl.paths.settings_file), transport, ctl.probes)
    try:
        assert again.view("new-app") is not None and again.view("reef-ghost") is not None
        assert again.launcher_mascot().id == "reefkit/coral"
        assert mascot_effects.interaction_for("reefkit/coral").movies == own.movies
    finally:
        again.shutdown()

    # and it changes the same way: a new picture under the same name, a longer movie, a new description
    redraws = []
    ctl.launcher_mascot_changed.connect(lambda: redraws.append(1))
    bigger = png(32, 32)
    publish_catalog(transport, signed, catalog_data, revision=2, mascot=png(), etag='"e2"')
    publish_secrets(transport, 2, {"rift-coral.png": bigger, "rift-abyss.png": abyss})
    longer = {"reefkit/coral": {**behaviour["reefkit/coral"], "movies": [{"file": "coral.webp", "ms": 4000}]}}
    publish_animations(transport, animations_manifest(files, longer, revision=2), files)
    check(ctl)
    assert ctl.view("shrimpit").app.description.endswith("révision 2.")
    assert widgets.icon_image("rift-coral.png").width() == 32 and redraws  # the logo is drawn again
    assert mascot_effects.interaction_for("reefkit/coral").movies[0][1] == 4000


def test_the_pictures_of_the_signed_secrets_are_drawn_while_the_catalogue_in_use_is_the_bundled_one(
    ctl,  # noqa: F811
    transport,
    signed,  # noqa: F811
):
    coral = png(16, 16)
    transport.routes[OFFICIAL_CATALOG_URL] = response(500)  # the catalogue is refused: the bundled one stays
    publish_secrets(transport, 1, {"rift-coral.png": coral})
    assert widgets.icon_image("rift-coral.png") is None
    check(ctl)
    assert ctl.catalog.source == "bundled" and ctl.catalog_error
    assert [v.id for v in ctl.mascot_variants("reefkit")] == ["reefkit/default", "reefkit/coral"]
    image = widgets.icon_image("rift-coral.png")
    assert image is not None and image.width() == 16  # downloaded, verified, and now used


def test_a_refreshed_animation_reaches_a_mascot_already_on_screen(qapp):
    """The logo of the sidebar is drawn once: a click must use what the manifests say now, not what they said then."""
    host = QWidget()
    label = MascotLabel(parent=host)
    pixmap = QPixmap(48, 48)
    pixmap.fill()
    label.set_mascot(pixmap, "demo/neon")
    label.resize(48, 48)
    played = []
    label.played.connect(played.append)
    try:
        label.play()
        mascot_effects.set_remote_interactions({"demo/neon": Behaviour("demo/neon", "swim")})  # a refresh, later
        label._cancel()
        label.play()
        assert played == ["spin", "swim"] and label.cursor().shape() == Qt.CursorShape.PointingHandCursor
    finally:
        label._cancel()
        host.close()


def test_an_answer_about_a_source_the_user_just_left_is_dropped_and_the_new_source_is_asked(launcher, monkeypatch):
    app = launcher()
    asked: list[CatalogStore] = []
    started, gate = threading.Event(), threading.Event()

    def refresh(self, transport):
        asked.append(self)
        if len(asked) == 1:
            started.set()
            gate.wait(5)
            return RefreshOutcome(self.load_offline(), error="answer of the old source")
        return RefreshOutcome(self.load_offline())

    monkeypatch.setattr(CatalogStore, "refresh", refresh)
    app.check_updates()
    assert started.wait(5)
    old = app.catalog_store
    app.set_official_catalog(False)  # the user leaves the official source while its answer is on its way
    gate.set()
    wait_until(lambda: len(asked) == 2 and not app._checking)
    assert asked[0] is old and asked[1] is app.catalog_store and old is not app.catalog_store
    assert app.catalog_error is None  # nothing of the old answer was adopted
