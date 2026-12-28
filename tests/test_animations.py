"""Remote mascot animations: the signed ``animations.json``, its files, the cache, and what a click then plays.

No network (fake transport) and no production data: ``sardiping/default`` and ``demo/default`` are made-up variants.
"""

# ruff: noqa: F811  (the fixtures imported below are used as test arguments)
from __future__ import annotations

import hashlib
import io
import json
import shutil
import struct
import wave
from datetime import date

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from reefkit_launcher.core import animations
from reefkit_launcher.core.animations import AnimationsError, Behaviour, Clip, check_media, parse_animations, usable
from reefkit_launcher.core.remote_catalog import OFFICIAL_CATALOG_URL, CatalogSource, CatalogStore
from reefkit_launcher.core.storage import Settings
from reefkit_launcher.paths import asset
from reefkit_launcher.ui import mascot_effects
from reefkit_launcher.ui.controller import Controller
from tests.conftest import response
from tests.test_mascot_effects import label, mgr, system  # noqa: F401  (fixtures)
from tests.test_remote_catalog import OFFICIAL, png, remote_data, serve, signature_file, store, trusted_key  # noqa: F401
from tests.test_ui_controller import check, cleanup_qt_objects, ctl, signed, wait_until  # noqa: F401  (fixtures)

BASE = OFFICIAL_CATALOG_URL.rsplit("/", 1)[0] + "/"
URL = BASE + "animations.json"
FILES = BASE + "assets/animations/"


def webp(width: int = 64, height: int = 64, extra: bytes = b"") -> bytes:
    """The header of an animated WebP (``VP8X``): all that ``check_media`` reads."""
    chunk = b"VP8X" + struct.pack("<I", 10) + b"\x02\x00\x00\x00" + (width - 1).to_bytes(3, "little")
    body = b"WEBP" + chunk + (height - 1).to_bytes(3, "little") + extra
    return b"RIFF" + struct.pack("<I", len(body)) + body


def gif(width: int = 64, height: int = 64, extra: bytes = b"") -> bytes:
    return b"GIF89a" + struct.pack("<HH", width, height) + b"\x00\x00\x00" + extra


def wav(frames: int = 800) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(2)
        sound.setframerate(8000)
        sound.writeframes(b"\x00\x00" * frames)
    return buffer.getvalue()


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def movie(variant: str = "sardiping/default", file: str = "show.webp", **changes) -> dict:
    return {variant: {"effect": "movie", "movies": [{"file": file, "ms": 3000}], **changes}}


def manifest(files: dict[str, bytes], interactions: dict, **changes) -> dict:
    data = {
        "animationsVersion": 1,
        "updated": "2026-12-27",
        "revision": 1,
        "files": {name: {"sha256": sha(raw), "size": len(raw)} for name, raw in files.items()},
        "interactions": interactions,
    }
    return {**data, **changes}


def publish_animations(transport, data: dict, files: dict[str, bytes], *, sig=None, url: str = URL) -> bytes:
    body = json.dumps(data).encode()
    transport.routes[url] = response(200, body)
    transport.routes[url + ".sig"] = response(200, signature_file(body) if sig is None else sig)
    for name, raw in files.items():
        transport.routes[url.rsplit("/", 1)[0] + "/assets/animations/" + name] = response(200, raw)
    return body


def fetched(transport) -> list[str]:
    return [url.rsplit("/", 1)[-1] for url, _ in transport.calls if url.startswith(FILES)]


SHOW = {"show.webp": webp()}


# --- the manifest ------------------------------------------------------------------------------------------


def test_a_manifest_declares_a_behaviour_per_variant_with_its_files():
    files = {"show.webp": webp(), "pop.wav": wav(), "fist.png": png(), "alt.gif": gif()}
    interactions = {
        **movie(
            sound="pop.wav",
            stage=3,
            mode="sequence",
            movies=[{"file": "show.webp", "ms": 5200}, {"file": "alt.gif", "ms": 900}],
        ),
        "demo/default": {"effect": "punch", "pictures": ["fist.png"], "sound": "pop.wav"},
        "demo/other": {"effect": "spin"},
    }
    book = parse_animations(manifest(files, interactions))
    first = book.interactions["sardiping/default"]
    assert (first.effect, first.stage, first.mode, first.sound) == ("movie", 3.0, "sequence", "pop.wav")
    assert first.clips == (Clip("show.webp", 5200), Clip("alt.gif", 900))
    assert book.interactions["demo/default"].pictures == ("fist.png",)
    assert book.interactions["demo/other"] == Behaviour("demo/other", "spin")
    assert set(book.needed()) == set(files)  # every declared file is played by someone here


def test_a_declared_file_nobody_plays_is_not_downloaded():
    book = parse_animations(manifest({**SHOW, "unused.wav": wav()}, movie()))
    assert set(book.needed()) == {"show.webp"}


def test_every_effect_of_the_vocabulary_is_one_the_mascot_knows_how_to_play(label):
    needs = {"movie": {"movies": [{"file": "a.webp", "ms": 100}]}, "punch": {"pictures": ["a.png"]}}
    needs["notes"] = needs["punch"]
    files = {"a.webp": webp(), "a.png": png()}
    for effect in animations.EFFECTS:
        book = parse_animations(manifest(files, {"demo/default": {"effect": effect, **needs.get(effect, {})}}))
        assert book.interactions["demo/default"].effect == effect
        mascot_effects.set_remote_interactions(book.interactions)
        label.set_mascot(label.old, "demo/default")
        played = []
        label.played.connect(played.append)
        QTest.mouseClick(label, Qt.MouseButton.LeftButton)
        assert played == [effect]
        label.set_mascot(label.old, "demo/other")  # ends whatever started
        label.played.disconnect()


@pytest.mark.parametrize(
    ("interaction", "problem"),
    [
        ({"effect": "movie"}, "movies"),  # a movie without a movie
        ({"effect": "movie", "movies": [{"file": "show.webp", "ms": 3000}], "pictures": ["a.png"]}, "pictures"),
        ({"effect": "punch"}, "pictures"),  # fists need their pictures: never the bundled ones of another mascot
        ({"effect": "notes", "pictures": ["a.png"], "movies": [{"file": "show.webp", "ms": 1}]}, "movies"),
        ({"effect": "spin", "pictures": ["a.png"]}, "pictures"),
        ({"effect": "movie", "movies": [{"file": "show.webp", "ms": 50}]}, "ms"),
        ({"effect": "movie", "movies": [{"file": "show.webp", "ms": 999_999}]}, "ms"),
        ({"effect": "movie", "movies": [{"file": "nope.webp", "ms": 1000}]}, "déclaré"),
        ({"effect": "movie", "movies": [{"file": "a.png", "ms": 1000}]}, "déclaré"),  # a PNG is no animation
        ({"effect": "punch", "pictures": ["show.webp", "a.wav"]}, "pictures"),  # a sound is no picture
        ({"effect": "spin", "sound": "a.png"}, "sound"),
        ({"effect": "spin", "sound": "../a.wav"}, "sound"),
        ({"effect": "spin", "mode": "shuffle"}, "mode"),
        ({"effect": "movie", "movies": [{"file": "show.webp", "ms": 1000}], "stage": 99}, "stage"),
        ({"effect": "movie", "movies": [{"file": "show.webp", "ms": 1000}], "stage": True}, "stage"),
        ({"effect": ["spin"]}, "effect"),
        ("spin", "objet"),
    ],
)
def test_an_invalid_behaviour_refuses_the_whole_manifest(interaction, problem):
    files = {"show.webp": webp(), "a.png": png(), "a.wav": wav()}
    with pytest.raises(AnimationsError, match=problem):
        parse_animations(manifest(files, {"demo/default": interaction}))


@pytest.mark.parametrize(
    "change",
    [
        {"animationsVersion": 2},
        {"updated": "2026-02-30"},
        {"updated": "demain"},
        {"revision": -1},
        {"minLauncherVersion": "dev"},
        {"files": []},
        {"interactions": []},
        {"files": {"../evil.webp": {"sha256": "0" * 64, "size": 1}}},
        {"files": {"/abs/evil.webp": {"sha256": "0" * 64, "size": 1}}},
        {"files": {"Show.webp": {"sha256": "0" * 64, "size": 1}}},
        {"files": {"run.exe": {"sha256": "0" * 64, "size": 1}}},
        {"files": {"show.webp": {"sha256": "ABC", "size": 1}}},
        {"files": {"show.webp": {"sha256": "0" * 64, "size": 0}}},
        {"files": {"show.webp": {"sha256": "0" * 64, "size": 99_000_000}}},
    ],
)
def test_a_malformed_manifest_is_refused(change):
    with pytest.raises(AnimationsError):
        parse_animations({**manifest(SHOW, movie()), **change})


def test_the_catalogue_cannot_carry_code_only_known_effects(caplog):
    # A behaviour of a newer ReefKit is skipped, so an older launcher never fails because of it ...
    book = parse_animations(manifest(SHOW, {**movie(), "demo/default": {"effect": "hologram", "script": "evil.py"}}))
    assert set(book.interactions) == {"sardiping/default"}
    # ... but nothing outside the vocabulary is ever played: unknown keys (a "script", a "command") are just data.
    book = parse_animations(manifest(SHOW, movie(command="calc.exe", script="import os")))
    assert not hasattr(book.interactions["sardiping/default"], "command")
    for bad in ("../x.webp", "C:/x.webp", "x.py", "x.webp.exe"):
        with pytest.raises(AnimationsError):
            parse_animations(manifest(SHOW, movie(movies=[{"file": bad, "ms": 1000}])))


def test_too_many_entries_are_refused():
    many = {f"app{n}/default": {"effect": "spin"} for n in range(animations.MAX_INTERACTIONS + 1)}
    with pytest.raises(AnimationsError, match="interactions"):
        parse_animations(manifest({}, many))


def test_a_file_too_big_for_its_use_is_refused_even_if_declared():
    big = {"fist.png": png(extra=b"\x00" * (animations.ROLES["picture"][1] + 1))}
    with pytest.raises(AnimationsError, match="dépasse"):
        parse_animations(manifest(big, {"demo/default": {"effect": "punch", "pictures": ["fist.png"]}}))


# --- formats -----------------------------------------------------------------------------------------------


def vp8l(width: int, height: int) -> bytes:
    bits = (width - 1) | ((height - 1) << 14)
    chunk = b"VP8L" + struct.pack("<I", 5) + b"\x2f" + struct.pack("<I", bits)
    body = b"WEBP" + chunk
    return b"RIFF" + struct.pack("<I", len(body)) + body + b"\x00" * 12


def vp8(width: int, height: int) -> bytes:
    chunk = b"VP8 " + struct.pack("<I", 10) + b"\x00\x00\x00\x9d\x01\x2a" + struct.pack("<HH", width, height)
    body = b"WEBP" + chunk
    return b"RIFF" + struct.pack("<I", len(body)) + body + b"\x00" * 12


def test_media_headers_and_dimensions_are_checked_for_every_format():
    assert check_media("a.webp", webp()) is None
    assert check_media("a.webp", vp8l(300, 200)) is None
    assert check_media("a.webp", vp8(300, 200)) is None
    assert check_media("a.gif", gif()) is None
    assert check_media("a.gif", b"GIF87a" + struct.pack("<HH", 9, 9) + b"\x00") is None
    assert check_media("a.png", png()) is None
    assert check_media("a.wav", wav()) is None
    side = animations.MAX_SIDE + 1
    huge = (("a.webp", webp(side, 8)), ("a.webp", vp8l(8, side)), ("a.webp", vp8(side, 8)), ("a.gif", gif(side, 8)))
    for name, data in (*huge, ("a.png", png(8, side))):
        assert check_media(name, data) == "dimensions de l'image refusées", name
    assert check_media("a.webp", webp(1, 1)) is None  # the smallest canvas
    for name, data in (
        ("a.webp", b"GIF89a" + b"\x00" * 40),
        ("a.webp", b""),
        ("a.gif", webp()),
        ("a.gif", b"GIF89"),
        ("a.png", gif()),
        ("a.png", b"\x89PNG"),
        ("a.wav", b"RIFF....WAVE"),
        ("a.wav", b""),
        ("a.exe", b"MZ" + b"\x00" * 50),
        ("a.webp", b"RIFF\x00\x00\x00\x00WEBPJUNK" + b"\x00" * 30),
    ):
        assert check_media(name, data), (name, data[:12])


def test_a_wav_that_winsound_cannot_play_is_refused():
    buffer = io.BytesIO(wav())
    raw = bytearray(buffer.getvalue())
    raw[20:22] = struct.pack("<H", 3)  # format tag 3: IEEE float, not PCM
    assert check_media("a.wav", bytes(raw))
    assert check_media("a.wav", wav(0)) == "son WAV illisible (PCM sans compression attendu)"


def test_a_wav_announcing_more_sound_than_the_file_holds_is_refused():
    raw = bytearray(wav())
    start = raw.index(b"data") + 4
    raw[start : start + 4] = (0xFFFFFFF0).to_bytes(4, "little")  # a size no file of 1 MiB can honour
    assert check_media("a.wav", bytes(raw)) == "son WAV tronqué ou à taille annoncée fausse"
    assert check_media("a.wav", wav()) is None  # an honest one is untouched


# --- what can be played now -------------------------------------------------------------------------------


def test_only_complete_intact_behaviours_are_usable_and_they_name_files_by_absolute_path(tmp_path):
    files = {"a.webp": webp(), "b.webp": webp(70, 70), "pop.wav": wav()}
    book = parse_animations(
        manifest(files, {**movie("one/default", "a.webp"), **movie("two/default", "b.webp", sound="pop.wav")})
    )
    for name, raw in files.items():
        (tmp_path / name).write_bytes(raw)
    ready = usable(book, tmp_path)
    assert set(ready) == {"one/default", "two/default"}
    assert ready["two/default"].sound == str(tmp_path / "pop.wav")
    assert ready["one/default"].clips == (Clip(str(tmp_path / "a.webp"), 3000),)
    (tmp_path / "pop.wav").unlink()  # one missing file: that behaviour only
    assert set(usable(book, tmp_path)) == {"one/default"}
    (tmp_path / "a.webp").write_bytes(webp() + b"\x00")  # altered: its size and hash no longer match
    assert usable(book, tmp_path) == {}


# --- download, cache, update, offline ---------------------------------------------------------------------


def adopt(store, transport, catalog_data, files=None, interactions=None, **changes):
    files = SHOW if files is None else files
    data = manifest(files, movie() if interactions is None else interactions, **changes)
    publish_animations(transport, data, files)
    serve(transport, remote_data(catalog_data))
    return store.refresh(transport)


def test_a_valid_animation_is_downloaded_verified_cached_and_used(store, transport, catalog_data):
    outcome = adopt(store, transport, catalog_data)
    behaviour = outcome.animations["sardiping/default"]
    assert behaviour.clips == (Clip(str(store.animations_dir / "show.webp"), 3000),)
    assert outcome.catalog.source == "remote" and outcome.error is None
    cached = sorted(p.name for p in store.dir.rglob("*") if p.is_file())
    assert cached == ["animations.json", "animations.meta.json", "catalog.json", "meta.json", "show.webp"]
    assert (store.animations_dir / "show.webp").read_bytes() == SHOW["show.webp"]
    assert store.load_animations() == outcome.animations  # and it is what a restart finds, with no network


def test_a_restart_without_network_keeps_playing_the_cached_animations(store, transport, catalog_data, tmp_path):
    adopt(store, transport, catalog_data)
    transport.routes.clear()
    offline = CatalogStore(store.bundled_path, tmp_path / "cache", OFFICIAL, today=lambda: date(2099, 6, 1))
    assert "sardiping/default" in offline.load_animations()
    outcome = offline.refresh(transport)  # every request fails: the cache stays
    assert "sardiping/default" in outcome.animations and outcome.error


def test_files_already_cached_and_intact_are_not_downloaded_again(store, transport, catalog_data):
    files = {"a.webp": webp(), "b.webp": webp(70, 70)}
    adopt(store, transport, catalog_data, files, {**movie("one/default", "a.webp"), **movie("two/default", "b.webp")})
    assert sorted(fetched(transport)) == ["a.webp", "b.webp"]
    before = len(fetched(transport))
    store.refresh(transport)
    assert len(fetched(transport)) == before  # nothing new: no file request at all


def test_an_updated_animation_replaces_only_the_file_that_changed_and_prunes_the_old_one(
    store, transport, catalog_data
):
    files = {"a.webp": webp(), "b.webp": webp(70, 70)}
    adopt(store, transport, catalog_data, files, {**movie("one/default", "a.webp"), **movie("two/default", "b.webp")})
    newer = {"a.webp": webp(80, 80), "b.webp": files["b.webp"]}
    adopt(
        store,
        transport,
        catalog_data,
        newer,
        {**movie("one/default", "a.webp"), **movie("two/default", "b.webp")},
        revision=2,
    )
    assert fetched(transport) == ["a.webp", "b.webp", "a.webp"]  # b was kept
    assert (store.animations_dir / "a.webp").read_bytes() == newer["a.webp"]
    # a manifest that drops a variant drops its files, and the other keeps playing
    adopt(store, transport, catalog_data, {"b.webp": files["b.webp"]}, movie("two/default", "b.webp"), revision=3)
    assert sorted(p.name for p in store.animations_dir.iterdir()) == ["b.webp"]
    assert set(store.load_animations()) == {"two/default"}


@pytest.mark.parametrize(
    "served",
    [
        webp() + b"\x00",  # not the size the manifest announced
        b"GIF89a" + b"\x00" * 60,  # the right size and hash but not a WebP (the manifest is wrong, not the wire)
        webp(5000, 5000),  # a canvas nobody should decode
    ],
)
def test_an_invalid_or_oversized_file_is_refused_and_its_variant_falls_back(store, transport, catalog_data, served):
    declared = webp() if served == webp() + b"\x00" else served
    data = manifest({"show.webp": declared}, movie())
    publish_animations(transport, data, {})
    transport.routes[FILES + "show.webp"] = response(200, served)
    serve(transport, remote_data(catalog_data))
    outcome = store.refresh(transport)
    assert outcome.animations == {} and outcome.catalog.source == "remote"  # the catalogue itself is adopted
    assert not (store.animations_dir / "show.webp").exists()


def test_a_corrupt_download_does_not_replace_the_good_cached_file(store, transport, catalog_data):
    adopt(store, transport, catalog_data)
    better = webp(90, 90)
    publish_animations(transport, manifest({"show.webp": better}, movie(), revision=2), {})
    transport.routes[FILES + "show.webp"] = response(200, better[:-3] + b"xyz")  # altered in transit
    outcome = store.refresh(transport)
    assert (store.animations_dir / "show.webp").read_bytes() == SHOW["show.webp"]
    # the new manifest is not adopted without its file: the animation in use keeps playing, now and after a restart
    assert set(outcome.animations) == {"sardiping/default"} and set(store.load_animations()) == {"sardiping/default"}
    assert json.loads(store.animations_path.read_text(encoding="utf-8"))["revision"] == 1


def test_a_renamed_file_that_cannot_be_downloaded_leaves_the_working_animation_alone_until_it_can(
    store, transport, catalog_data
):
    adopt(store, transport, catalog_data)
    renamed = {"show-2.webp": webp(90, 90)}
    data = manifest(renamed, movie(file="show-2.webp"), revision=2)
    publish_animations(transport, data, {})  # published, but its file does not answer yet
    assert set(store.refresh(transport).animations) == {"sardiping/default"}
    assert (store.animations_dir / "show.webp").is_file() and not (store.animations_dir / "show-2.webp").exists()
    transport.routes[FILES + "show-2.webp"] = response(200, renamed["show-2.webp"])
    outcome = store.refresh(transport)
    assert outcome.animations["sardiping/default"].clips[0].file.endswith("show-2.webp")
    assert sorted(p.name for p in store.animations_dir.iterdir()) == ["show-2.webp"]  # the old file goes with it


def test_a_cached_file_altered_on_disk_is_never_played(store, transport, catalog_data):
    adopt(store, transport, catalog_data)
    (store.animations_dir / "show.webp").write_bytes(b"not what was signed")
    assert store.load_animations() == {}
    transport.routes.clear()
    assert store.refresh(transport).animations == {}


def test_a_missing_file_is_asked_for_again_at_the_next_refresh(store, transport, catalog_data):
    data = manifest(SHOW, movie())
    publish_animations(transport, data, {})  # the file is not published yet
    serve(transport, remote_data(catalog_data))
    assert store.refresh(transport).animations == {}
    transport.routes[FILES + "show.webp"] = response(200, SHOW["show.webp"])
    assert "sardiping/default" in store.refresh(transport).animations


def test_a_tampered_cached_manifest_is_ignored(store, transport, catalog_data):
    adopt(store, transport, catalog_data)
    store.animations_path.write_text(json.dumps(manifest(SHOW, movie("other/default"))), encoding="utf-8")
    assert store.load_animations() == {}


def test_an_unsigned_forged_or_wrongly_signed_manifest_is_never_adopted(store, transport, catalog_data):
    data = manifest(SHOW, movie())
    publish_animations(transport, data, SHOW, sig=signature_file(b"something else"))
    serve(transport, remote_data(catalog_data))
    assert store.refresh(transport).animations == {}
    assert not store.animations_path.exists() and not store.animations_dir.exists()
    transport.routes[URL + ".sig"] = response(404)
    assert store.refresh(transport).animations == {}


def test_an_older_manifest_cannot_take_animations_back(store, transport, catalog_data):
    adopt(store, transport, catalog_data, revision=5)
    publish_animations(transport, manifest({}, {"x/default": {"effect": "spin"}}, revision=4), {})
    assert set(store.refresh(transport).animations) == {"sardiping/default"}  # revision 4 < 5: refused
    publish_animations(transport, manifest({}, {"x/default": {"effect": "spin"}}, updated="2026-12-01", revision=9), {})
    assert set(store.refresh(transport).animations) == {"sardiping/default"}  # an older day, whatever the revision


def test_a_manifest_dated_in_the_future_or_needing_a_newer_launcher_is_refused(store, transport, catalog_data):
    adopt(store, transport, catalog_data, updated="2100-01-01")
    assert store.load_animations() == {}
    adopt(store, transport, catalog_data, minLauncherVersion="99.0.0")
    assert store.load_animations() == {}
    adopt(store, transport, catalog_data, minLauncherVersion=store.launcher_version)
    assert "sardiping/default" in store.load_animations()


def test_no_manifest_published_keeps_what_is_in_use(store, transport, catalog_data):
    adopt(store, transport, catalog_data)
    transport.routes[URL] = response(404)
    assert "sardiping/default" in store.refresh(transport).animations


def test_a_custom_catalogue_never_brings_animations(store, transport, catalog_data, tmp_path):
    url = "https://raw.githubusercontent.com/AoHaneX/other/main/catalog.json"
    custom = CatalogStore(store.bundled_path, tmp_path / "cache2", CatalogSource(url, False), today=store.today)
    serve(transport, remote_data(catalog_data), url=url, sig=b"")
    publish_animations(transport, manifest(SHOW, movie()), SHOW, url=url.rsplit("/", 1)[0] + "/animations.json")
    outcome = custom.refresh(transport)
    assert outcome.animations == {} and not any(u.endswith("animations.json") for u, _ in transport.calls)
    assert CatalogStore(store.bundled_path, tmp_path / "cache3", None).refresh(transport).animations == {}


def test_publishing_animations_changes_nothing_an_older_launcher_reads(store, transport, catalog_data, tmp_path):
    """An older launcher asks for the catalogue, its signature and its icons only: with or without animations
    published next to them, those requests and the catalogue it caches are the same."""
    serve(transport, remote_data(catalog_data))
    store.refresh(transport)
    other_transport = type(transport)()
    other = CatalogStore(store.bundled_path, tmp_path / "other", OFFICIAL, today=store.today)
    serve(other_transport, remote_data(catalog_data))
    publish_animations(other_transport, manifest(SHOW, movie()), SHOW)
    assert "sardiping/default" in other.refresh(other_transport).animations

    def old_view(t):
        return sorted(u for u, _ in t.calls if "animations" not in u)

    assert old_view(transport) == old_view(other_transport) and old_view(transport)
    assert (store.dir / "catalog.json").read_bytes() == (other.dir / "catalog.json").read_bytes()
    assert not any("animation" in key.lower() for key in json.loads((other.dir / "catalog.json").read_text("utf-8")))


# --- through the controller --------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def no_remote_interactions():
    yield
    mascot_effects.set_remote_interactions({})


def test_the_controller_uses_the_animations_of_a_check_and_after_a_restart_while_offline(
    ctl, transport, signed, catalog_data
):
    assert mascot_effects.interaction_for("sardiping/default") is None
    signed.serve(transport, signed.remote_data(catalog_data))
    publish_animations(transport, manifest(SHOW, movie()), SHOW)
    check(ctl)
    own = mascot_effects.interaction_for("sardiping/default")
    assert own.effect == "movie" and own.movies[0][0].endswith("show.webp")
    transport.routes.clear()
    again = Controller(ctl.paths, Settings.load(ctl.paths.settings_file), transport, ctl.probes)
    assert mascot_effects.interaction_for("sardiping/default").movies == own.movies
    again.shutdown()
    ctl.set_official_catalog(False)  # a custom or absent official source brings none
    assert mascot_effects.interaction_for("sardiping/default") is None


# --- what a click plays -----------------------------------------------------------------------------------


@pytest.fixture
def remote(tmp_path):
    """Real animated WebP files (copies of shipped ones), as the cache would hold them."""
    for name in ("clock.webp", "squidlink-electricity.webp"):
        shutil.copy(asset("mascots", name), tmp_path / f"remote-{name}")
    shutil.copy(asset("mascots", "punch.wav"), tmp_path / "remote-punch.wav")

    def make(variant="demo/default", effect="movie", clips=("remote-clock.webp",), **changes) -> Behaviour:
        return Behaviour(variant, effect, tuple(Clip(str(tmp_path / name), 100) for name in clips), **changes)

    make.dir = tmp_path
    return make


def click(label):
    QTest.mouseClick(label, Qt.MouseButton.LeftButton)


def playing(label) -> str:
    return label.movie().fileName().replace("\\", "/").rsplit("/", 1)[-1]


def test_a_remote_movie_plays_for_its_variant_and_for_no_other(label, remote):
    mascot_effects.set_remote_interactions({"shrimpit/golden": remote("shrimpit/golden")})
    label.set_mascot(label.old, "shrimpit/golden")
    click(label)
    assert playing(label) == "remote-clock.webp"
    wait_until(lambda: label.movie() is None)
    assert label.pixmap().toImage() == label.old.toImage()
    label.set_mascot(label.new, "shrimpit/fried")  # another variant of the same application: its own turn
    click(label)
    assert label.movie() is None and label._spin is not None
    label._stop()
    label.set_mascot(label.old, "shrimpit/default")  # the official one keeps its own animations
    click(label)
    assert playing(label) in ("shrimpit-quality.webp", "shrimpit-shrink.webp")


def test_a_remote_behaviour_wins_over_the_shipped_one_until_it_goes_away(label, remote):
    label.set_mascot(label.old, "jellytimer/default")
    mascot_effects.set_remote_interactions(
        {"jellytimer/default": remote("jellytimer/default", clips=("remote-squidlink-electricity.webp",))}
    )
    label.set_mascot(label.old, "jellytimer/default")  # a refresh of the same mascot picks it up
    click(label)
    assert playing(label) == "remote-squidlink-electricity.webp" and label.sounds == []  # not the clock's tick
    label._stop()
    mascot_effects.set_remote_interactions({})  # files missing or manifest gone: the shipped one is back
    label.set_mascot(label.old, "jellytimer/default")
    click(label)
    assert playing(label) == "clock.webp" and label.sounds == ["clock.wav"]


def test_an_official_mascot_without_a_declared_animation_stays_a_picture(label, remote):
    label.set_mascot(label.old, "sardiping/default")
    assert label.cursor().shape() == Qt.CursorShape.ArrowCursor
    click(label)
    assert label.movie() is None and label._spin is None
    mascot_effects.set_remote_interactions({"sardiping/default": remote("sardiping/default")})
    label.set_mascot(label.old, "sardiping/default")
    assert label.cursor().shape() == Qt.CursorShape.PointingHandCursor
    click(label)
    assert playing(label) == "remote-clock.webp"


def test_several_movies_play_at_random_or_in_order(label, remote):
    both = ("remote-clock.webp", "remote-squidlink-electricity.webp")
    mascot_effects.set_remote_interactions({"demo/default": remote(clips=both)})
    label.set_mascot(label.old, "demo/default")
    seen = set()
    for _ in range(40):
        click(label)
        seen.add(playing(label))
        wait_until(lambda: label.movie() is None)
        if len(seen) == 2:
            break
    assert seen == set(both)
    mascot_effects.set_remote_interactions({"demo/default": remote(clips=both, mode="sequence")})
    label.set_mascot(label.old, "demo/default")
    order = []
    for _ in range(5):
        click(label)
        order.append(playing(label))
        wait_until(lambda: label.movie() is None)
    assert order == [both[0], both[1], both[0], both[1], both[0]]


def test_a_remote_sound_plays_with_any_effect_and_is_cut_when_the_mascot_changes(label, remote):
    sound = str(remote.dir / "remote-punch.wav")
    mascot_effects.set_remote_interactions({"demo/default": remote(effect="spin", clips=(), sound=sound)})
    label.set_mascot(label.old, "demo/default")
    click(label)
    assert label.sounds == [sound] and label._spin is not None
    label.set_mascot(label.new, "demo/other")
    assert label.stops == [1] and label._spin is None
    mascot_effects.set_remote_interactions({"demo/default": remote(clips=("missing.webp",), sound=sound)})
    label.set_mascot(label.old, "demo/default")
    click(label)  # the movie cannot start: no sound either
    assert label.sounds == [sound] and label.movie() is None


def test_a_movie_on_a_bigger_stage_keeps_the_mascot_where_it_is_and_ends_cleanly(label, remote):
    mascot_effects.set_remote_interactions({"demo/default": remote(stage=3.0)})
    label.set_mascot(label.old, "demo/default")
    click(label)
    stage = label._stage
    host = label.window()
    centre = label.mapTo(host, label.rect().center())
    assert stage.isVisible() and stage.movie() is not None and label.movie() is None
    assert stage.width() == 3 * label.old.width() and abs(stage.geometry().center().x() - centre.x()) <= 1
    assert abs(stage.geometry().center().y() - centre.y()) <= 1
    assert label.pixmap().toImage() != label.old.toImage()  # the stage draws the mascot meanwhile
    wait_until(lambda: not stage.isVisible())
    assert label.pixmap().toImage() == label.old.toImage() and stage.movie() is None
    click(label)  # a mascot replaced during the animation: it ends at once, the new picture is shown
    label.set_mascot(label.new, "demo/other")
    assert (
        not stage.isVisible() and label.pixmap().toImage() == label.new.toImage() and not label._movie_timer.isActive()
    )


def test_fists_and_notes_use_the_pictures_of_the_manifest_never_the_shipped_ones(label, remote, tmp_path):
    (tmp_path / "fist.png").write_bytes(png(37, 37))
    pictures = (str(tmp_path / "fist.png"),)
    mascot_effects.set_remote_interactions({"demo/default": remote(effect="punch", clips=(), pictures=pictures)})
    label.set_mascot(label.old, "demo/default")
    click(label)
    assert [fist.pixmap.width() for fist in label._overlay.fists] == [37]
    label._overlay.clear()
    mascot_effects.set_remote_interactions(
        {"demo/other": remote("demo/other", effect="notes", clips=(), pictures=pictures)}
    )
    label.set_mascot(label.old, "demo/other")
    click(label)
    assert label._notes.notes and {note.pixmap.width() for note in label._notes.notes} == {37}
    label._notes.clear()


def test_a_variant_keeps_its_identity_whatever_the_remote_does(label, remote):
    """Changing what a remote animation plays never changes which variant is shown."""
    label.set_mascot(label.old, "shrimpit/golden")
    for behaviours in (
        {"shrimpit/golden": remote("shrimpit/golden")},
        {},
        {"shrimpit/default": remote("shrimpit/default")},
    ):
        mascot_effects.set_remote_interactions(behaviours)
        label.set_mascot(label.old, "shrimpit/golden")
        assert label._variant == "shrimpit/golden" and label.pixmap().toImage() == label.old.toImage()
