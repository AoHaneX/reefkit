"""Click effects of the details-page mascot: spin, fist (OctoTap), clock (JellyTimer), colors (CoralPick)."""

from __future__ import annotations

import math
import wave
from dataclasses import replace

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBitmap, QImage, QMovie, QPixmap, QRegion
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QWidget

from reefkit_launcher.paths import asset
from reefkit_launcher.ui import mascot_effects
from reefkit_launcher.ui.app_page import AppPage
from tests.conftest import SHIPPED_CATALOG_DATA
from tests.test_app_manager import mgr, system  # noqa: F401  (fixtures)
from tests.test_ui_controller import wait_until


def test_every_interaction_belongs_to_an_official_mascot_and_has_its_assets():
    ids = {entry["id"] for entry in SHIPPED_CATALOG_DATA["applications"]}
    interactions = mascot_effects.INTERACTIONS
    # Only official mascots are declared today: a variant never inherits the official one's animation, it spins.
    assert {key.split("/")[0] for key in interactions} - {"reefkit"} <= ids
    assert {key: interaction.effect for key, interaction in interactions.items()} == {
        "reefkit/default": "spin",
        "shrimpit/default": "movie",
        "narwhave/default": "notes",
        "octotap/default": "punch",
        "jellytimer/default": "movie",
        "coralpick/default": "movie",
        "manta-layers/default": "swim",
        "squidlink/default": "movie",
    }
    for interaction in interactions.values():
        files = [name for name, _ in interaction.movies] + ([interaction.sound] if interaction.sound else [])
        assert all(asset("mascots", name).is_file() for name in files)
    assert len(list(asset("mascots").glob("punch-*.webp"))) == 4
    for name, seconds in (("punch.wav", 1.0), ("clock.wav", 4.0)):
        with wave.open(str(asset("mascots", name))) as sound:  # winsound plays PCM WAV only
            assert abs(sound.getnframes() / sound.getframerate() - seconds) < 0.1


def test_the_clock_animation_is_a_valid_37_frame_webp(qapp):
    movie = QMovie(str(asset("mascots", "clock.webp")))
    assert movie.isValid() and movie.frameCount() == 37  # 37 frames of 100 ms = CLOCK_MS


def test_the_coralpick_animation_is_a_valid_animated_webp(qapp):
    movie = QMovie(str(asset("mascots", "coralpick-colors.webp")))
    assert movie.isValid() and movie.frameCount() > 1


def visible_box(image):
    return QRegion(QBitmap.fromImage(image.createAlphaMask())).boundingRect()


@pytest.mark.parametrize(
    ("animation", "icon"),
    [
        ("coralpick-colors.webp", "coralpick.png"),
        ("squidlink-electricity.webp", "squidlink.png"),
        ("clock.webp", "jellytimer.png"),
        ("shrimpit-quality.webp", "shrimpit.png"),
        ("shrimpit-shrink.webp", "shrimpit.png"),
    ],
)
def test_an_animation_starts_exactly_where_its_still_is(qapp, animation, icon):
    """No jump in size or place when the click swaps the still for the animation."""
    movie = QMovie(str(asset("mascots", animation)))
    movie.jumpToFrame(0)
    first = movie.currentImage()
    still = QImage(str(asset("apps", icon)))
    assert first.size() == still.size()
    box = [visible_box(first), visible_box(still)]
    # the still has soft edges, the animation hard ones: a pixel or two of difference is the edge, not a jump
    assert abs(box[0].height() - box[1].height()) <= 2 and abs(box[0].center().y() - box[1].center().y()) <= 2
    assert abs(box[0].width() - box[1].width()) <= 2 and abs(box[0].center().x() - box[1].center().x()) <= 2


@pytest.mark.parametrize(
    ("animation", "icon"),
    [
        ("squidlink-electricity.webp", "squidlink.png"),
        ("clock.webp", "jellytimer.png"),
        ("shrimpit-quality.webp", "shrimpit.png"),
    ],
)
def test_these_animations_never_grow_or_shrink(qapp, animation, icon):
    """Their mascot keeps its silhouette: every frame has the still's visible size (Cory and Manta really move)."""
    movie = QMovie(str(asset("mascots", animation)))
    still = visible_box(QImage(str(asset("apps", icon))))
    assert movie.frameCount() > 1
    for number in range(movie.frameCount()):
        movie.jumpToFrame(number)
        box = visible_box(movie.currentImage())
        assert abs(box.height() - still.height()) <= 2 and abs(box.width() - still.width()) <= 2, number


def test_shrimpit_shrinking_animation_never_goes_beyond_the_still(qapp):
    """It really shrinks (that is the animation), but never outside the still's silhouette."""
    movie = QMovie(str(asset("mascots", "shrimpit-shrink.webp")))
    still = visible_box(QImage(str(asset("apps", "shrimpit.png"))))
    smallest = still.height()
    for number in range(movie.frameCount()):
        movie.jumpToFrame(number)
        box = visible_box(movie.currentImage())
        assert box.height() <= still.height() + 2 and box.width() <= still.width() + 2
        smallest = min(smallest, box.height())
    assert smallest < still.height() / 2


def test_shrimpit_lengths_match_its_animations(qapp):
    for name, milliseconds in mascot_effects.SHRIMP_MOVIES:
        movie = QMovie(str(asset("mascots", name)))
        movie.jumpToFrame(0)
        total = 0
        for number in range(movie.frameCount()):
            movie.jumpToFrame(number)
            total += movie.nextFrameDelay()
        assert abs(total - milliseconds) < 100, name


def test_there_are_five_different_music_notes(qapp):
    pictures = mascot_effects.note_pictures()
    assert len(pictures) == 5 and not any(p.isNull() for p in pictures)
    assert len({p.toImage().cacheKey() for p in pictures}) == 5


def test_narwhave_hops_twice_a_little_and_never_leaves_its_picture():
    heights = [mascot_effects.bob_offset(i / 100) for i in range(101)]
    assert heights[0] == 0 and heights[-1] == 0
    assert 0 < max(heights) <= mascot_effects.BOB_PX and min(heights) == 0  # it only goes up, a little
    peaks = [
        i for i in range(1, 100) if heights[i] >= heights[i - 1] and heights[i] > heights[i + 1] and heights[i] > 2
    ]
    assert 2 <= len(peaks) <= 6  # two hops (a rounded peak can span a few samples)
    assert mascot_effects.BOB_PX < 15  # less than the free space above Narwhave's picture at 160 px


def test_narwhave_mascot_keeps_its_size_while_it_hops(page):
    page.show_app("narwhave")
    drawn = []
    set_pixmap = page.icon.setPixmap
    page.icon.setPixmap = lambda picture: (drawn.append(picture), set_pixmap(picture))
    click(page)
    wait_until(lambda: len(drawn) > 5)
    assert len({(p.size().width(), p.size().height(), p.devicePixelRatio()) for p in drawn}) == 1


def test_a_note_climbs_out_of_the_window_and_fades_on_the_way():
    start = mascot_effects.note_pose(0, 300, 400, 50, 20, 10, 0.3)
    end = mascot_effects.note_pose(1, 300, 400, 50, 20, 10, 0.3)
    assert abs(start[1] - 400) < 1e-9 and start[3] == 1.0
    assert end[1] <= -50 and end[3] == 0.0  # above the top edge, gone
    ys = [mascot_effects.note_pose(i / 50, 300, 400, 50, 20, 10, 0.3)[1] for i in range(51)]
    assert ys == sorted(ys, reverse=True)  # it only goes up
    assert mascot_effects.note_pose(mascot_effects.NOTE_FADE - 0.01, 300, 400, 50, 20, 10, 0.3)[3] == 1.0
    xs = [mascot_effects.note_pose(i / 50, 300, 400, 50, 20, 10, 0.3)[0] for i in range(51)]
    assert max(xs) - min(xs) < 80  # it sways and drifts a little, it does not wander off


ORIGIN = QPointF(300, 200)


def swim(p, from_left=True, away_left=False):
    return mascot_effects.swim_pose(p, 900, 700, ORIGIN, 160, 875, from_left, away_left)


def test_the_swimming_mascot_starts_and_ends_exactly_on_its_place_at_its_size():
    for flags in ((True, True), (False, False)):
        assert swim(0.0, *flags) == (300.0, 200.0, 160.0, 0.0)
        assert swim(1.0, *flags) == (300.0, 200.0, 160.0, 0.0)


def test_the_swimming_mascot_leaves_comes_back_huge_then_returns_from_below():
    assert swim(0.19) is None and swim(0.72) is None  # out of sight between the three moves
    _, y, side, _ = swim(0.15)
    assert y < 200 and side < 160  # heads for the top, getting smaller
    sides = [swim(0.22 + 0.48 * i / 20)[2] for i in range(1, 20)]
    assert min(sides) > 700  # foreground: bigger than the window's short side
    xs = [swim(0.22 + 0.48 * i / 20)[0] for i in range(1, 20)]
    assert xs == sorted(xs)  # it crosses the window from left to right
    mirrored = [swim(0.22 + 0.48 * i / 20, from_left=False)[0] for i in range(1, 20)]
    assert mirrored == sorted(mirrored, reverse=True)
    assert swim(0.75)[1] > 700 and swim(0.75)[2] > 160  # back from below the window, still big
    ys = [swim(0.74 + 0.26 * i / 10)[1] for i in range(11)]
    assert ys == sorted(ys, reverse=True)  # and rising to its place


def test_the_antennae_lead_the_way_wherever_it_goes():
    """Its heading (the top of the picture) is the direction of travel: out, across the window and back."""
    step = 0.0005
    for flags in ((True, True), (True, False), (False, True), (False, False)):
        moving = [0.05 + 0.1 * i / 10 for i in range(1, 10)]  # leaving (it has turned by then)
        moving += [0.23 + 0.46 * i / 25 for i in range(1, 25)] + [0.75 + 0.24 * i / 10 for i in range(10)]
        for p in moving:
            before, after = swim(p - step, *flags), swim(p + step, *flags)
            _, _, _, angle = swim(p, *flags)
            expected = math.degrees(math.atan2(after[1] - before[1], after[0] - before[0])) + 90
            assert abs((angle - expected + 180) % 360 - 180) < 2, (flags, p, angle, expected)


def test_a_fist_flies_in_fast_stays_then_fades_out():
    assert mascot_effects.fist_frame(0) == (0.0, 1.0)
    flown, opacity = mascot_effects.fist_frame(mascot_effects.IMPACT)
    assert (flown, opacity) == (1.0, 1.0)
    assert mascot_effects.fist_frame(0.5) == (1.0, 1.0)
    assert mascot_effects.fist_frame(1.0) == (1.0, 0.0)
    steps = [mascot_effects.fist_frame(i / 100)[0] for i in range(13)]
    assert steps == sorted(steps)


@pytest.fixture
def page(mgr, monkeypatch):  # noqa: F811
    sounds = []
    monkeypatch.setattr(mascot_effects, "play_sound", sounds.append)
    for key, interaction in list(mascot_effects.INTERACTIONS.items()):  # every movie lasts a tenth of a second
        short = tuple((name, 100) for name, _ in interaction.movies)
        monkeypatch.setitem(mascot_effects.INTERACTIONS, key, replace(interaction, movies=short))
    monkeypatch.setattr(mascot_effects, "SWIM_MS", 300)
    monkeypatch.setattr(mascot_effects, "NOTE_SPEED", (4000, 4000))  # a note leaves in a tenth of a second
    monkeypatch.setattr(mascot_effects, "SPIN_MS", 80)
    window = QWidget()
    window.resize(900, 700)
    page = AppPage(mgr, window)
    page.resize(900, 700)
    window.show()
    page.sounds = sounds
    yield page
    window.close()


def click(page):
    QTest.mouseClick(page.icon, Qt.MouseButton.LeftButton)


def test_octotap_mascot_throws_a_fist_with_its_punch_each_click(page):
    page.show_app("octotap")
    assert page.icon.cursor().shape() == Qt.CursorShape.PointingHandCursor
    click(page)
    click(page)  # fast clicks stack fists
    overlay = page.icon._overlay
    assert overlay.isVisible() and len(overlay.fists) == 2
    assert page.sounds == ["punch.wav", "punch.wav"]
    wait_until(lambda: not overlay.isVisible(), timeout_ms=4000)  # they fade out, the window is free again


def test_jellytimer_mascot_plays_its_clock_once_then_comes_back(page):
    page.show_app("jellytimer")
    still = page.icon.pixmap().toImage()
    click(page)
    assert page.icon.movie() is not None and page.sounds == ["clock.wav"]
    click(page)  # ignored while it plays: no second sound
    assert page.sounds == ["clock.wav"]
    wait_until(lambda: page.icon.movie() is None or page.icon.movie().currentFrameNumber() > 0)  # it really plays
    wait_until(lambda: page.icon.movie() is None)
    assert page.icon.pixmap().toImage() == still


def test_coralpick_mascot_changes_colors_once_then_comes_back(page):
    page.show_app("coralpick")
    still = page.icon.pixmap().toImage()
    click(page)
    assert page.icon.movie() is not None and page.sounds == []  # no sound for this one
    wait_until(lambda: page.icon.movie() is None)
    assert page.icon.pixmap().toImage() == still


def test_manta_layers_mascot_swims_off_and_comes_back_to_its_place(page):
    page.show_app("manta-layers")
    still = page.icon.pixmap().toImage()
    click(page)
    swimmer = page.icon._swimmer
    assert swimmer.isVisible() and page.icon.pixmap().toImage() != still  # the label is emptied, the overlay draws it
    click(page)  # ignored while it swims
    wait_until(lambda: not swimmer.isVisible())
    assert page.icon.pixmap().toImage() == still and page.sounds == []


def test_squidlink_mascot_crackles_once_then_comes_back(page):
    page.show_app("squidlink")
    still = page.icon.pixmap().toImage()
    click(page)
    assert page.icon.movie() is not None and page.sounds == []
    wait_until(lambda: page.icon.movie() is None)
    assert page.icon.pixmap().toImage() == still


def test_narwhave_mascot_sends_one_to_three_different_notes_per_click_and_they_stack(page):
    page.show_app("narwhave")
    still = page.icon.pixmap().toImage()
    assert page.icon.cursor().shape() == Qt.CursorShape.PointingHandCursor
    click(page)
    overlay = page.icon._notes
    first = list(overlay.notes)
    assert overlay.isVisible() and 1 <= len(first) <= 3
    assert len({id(n.pixmap) for n in first}) == len(first)  # different notes in one burst
    assert not page.icon._busy and page.sounds == []  # no sound; the mascot only hops on the spot
    for _ in range(30):  # clicking again adds more, up to a limit
        click(page)
    assert len(first) < len(overlay.notes) <= mascot_effects.MAX_NOTES
    wait_until(lambda: not overlay.isVisible() and not overlay.notes)  # they all fly away and disappear
    wait_until(lambda: page.icon._bob.state() != page.icon._bob.State.Running)
    assert page.icon.pixmap().toImage() == still  # and the mascot is back, same picture


def test_shrimpit_mascot_plays_one_of_its_two_animations_then_comes_back(page):
    seen = set()
    page.show_app("shrimpit")
    still = page.icon.pixmap().toImage()
    for _ in range(40):  # at random: after enough clicks both have played
        click(page)
        assert page.icon.movie() is not None and page.sounds == [] and page.icon._spin is None
        seen.add(page.icon.movie().fileName().rsplit("\\", 1)[-1].rsplit("/", 1)[-1])
        wait_until(lambda: page.icon.movie() is None)
        assert page.icon.pixmap().toImage() == still
        if len(seen) == 2:
            break
    assert seen == {"shrimpit-quality.webp", "shrimpit-shrink.webp"}


def test_the_reefkit_logo_spins_once_at_its_own_size_then_comes_back(qapp, monkeypatch):
    monkeypatch.setattr(mascot_effects, "SPIN_MS", 80)
    logo = QPixmap(96, 96)
    logo.setDevicePixelRatio(2)  # a high-density screen: 192 real pixels for 96 logical ones
    logo.fill(Qt.GlobalColor.red)
    label = mascot_effects.MascotLabel()
    label.set_mascot(logo, "reefkit/default")
    label.show()
    assert label.cursor().shape() == Qt.CursorShape.PointingHandCursor
    drawn = []
    set_pixmap = label.setPixmap
    monkeypatch.setattr(label, "setPixmap", lambda picture: (drawn.append(picture), set_pixmap(picture)))
    QTest.mouseClick(label, Qt.MouseButton.LeftButton)
    assert label._spin is not None
    wait_until(lambda: label._spin is None)
    assert len(drawn) > 2  # turned several times, then the still again
    assert all(p.size() == logo.size() and p.devicePixelRatio() == 2 for p in drawn)  # never grows or shrinks
    assert drawn[-1].toImage() == logo.toImage()
    label.close()


def test_an_application_without_an_effect_stays_a_plain_picture(page):
    page.show_app("reefkit-tools")
    assert page.icon.cursor().shape() == Qt.CursorShape.ArrowCursor
    click(page)
    assert page.sounds == [] and page.icon._spin is None and page.icon.movie() is None


def test_another_application_ends_the_running_effect_but_a_refresh_does_not(page):
    page.show_app("jellytimer")
    click(page)
    page.refresh()
    assert page.icon.movie() is not None  # same application: it finishes
    page.show_app("shrimpit")
    assert page.icon.movie() is None and page.icon.cursor().shape() == Qt.CursorShape.PointingHandCursor


# --- mascot variants: each one has its own interaction -------------------------------------------------------

SHRIMP_VARIANTS = ("missingno", "fried", "skeleton", "golden")


def test_a_variant_without_its_own_animation_turns_once_on_itself():
    assert mascot_effects.interaction_for("shrimpit/golden") is mascot_effects.BASE_INTERACTION
    assert mascot_effects.interaction_for("shrimpit/default") is mascot_effects.INTERACTIONS["shrimpit/default"]
    assert mascot_effects.interaction_for("reefkit-tools/default") is None  # an official mascot stays a picture


def test_the_four_secret_shrimpit_variants_spin_instead_of_playing_the_official_animation(page):
    for code in ("404", "FRIED", "HALLOWEEN", "GOLDEN"):
        page.controller.redeem(code)
    for variant in SHRIMP_VARIANTS:
        assert page.controller.set_mascot("shrimpit", f"shrimpit/{variant}")
        page.show_app("shrimpit")
        assert page.icon._variant == f"shrimpit/{variant}"
        assert page.icon.cursor().shape() == Qt.CursorShape.PointingHandCursor
        still = page.icon.pixmap().toImage()
        played = []
        page.icon.played.connect(played.append)
        click(page)
        assert played == ["spin"] and page.icon._spin is not None
        assert page.icon.movie() is None and page.sounds == []  # none of the official mascot's animations
        wait_until(lambda: page.icon._spin is None)
        assert page.icon.pixmap().toImage() == still  # and it is back on its picture
    page.controller.set_mascot("shrimpit", None)
    page.show_app("shrimpit")
    click(page)
    assert page.icon.movie() is not None and page.icon._spin is None  # the official one plays its own again


def test_a_variant_with_its_own_interaction_does_not_change_the_others(page, monkeypatch):
    own = mascot_effects.Interaction("movie", (("clock.webp", 100),))
    monkeypatch.setitem(mascot_effects.INTERACTIONS, "shrimpit/golden", own)
    page.controller.redeem("GOLDEN")
    page.controller.redeem("FRIED")
    page.controller.set_mascot("shrimpit", "shrimpit/golden")
    page.show_app("shrimpit")
    click(page)
    assert page.icon.movie() is not None and page.icon._spin is None
    page.controller.set_mascot("shrimpit", "shrimpit/fried")
    page.show_app("shrimpit")
    assert page.icon.movie() is None  # the other variant did not keep the animation
    click(page)
    assert page.icon._spin is not None and page.icon.movie() is None


@pytest.fixture
def label(qapp, monkeypatch):
    sounds, stops = [], []
    monkeypatch.setattr(mascot_effects, "play_sound", sounds.append)
    monkeypatch.setattr(mascot_effects, "stop_sound", lambda: stops.append(1))
    for key, interaction in list(mascot_effects.INTERACTIONS.items()):
        monkeypatch.setitem(
            mascot_effects.INTERACTIONS,
            key,
            replace(interaction, movies=tuple((n, 5000) for n, _ in interaction.movies)),
        )
    monkeypatch.setattr(mascot_effects, "SWIM_MS", 5000)
    monkeypatch.setattr(mascot_effects, "SPIN_MS", 5000)
    window = QWidget()
    window.resize(400, 400)
    mascot = mascot_effects.MascotLabel(parent=window)
    mascot.move(100, 100)
    old, new = QPixmap(96, 96), QPixmap(96, 96)
    old.fill(Qt.GlobalColor.red)
    new.fill(Qt.GlobalColor.blue)
    mascot.set_mascot(old, "placeholder/default")
    window.show()
    mascot.sounds, mascot.stops, mascot.old, mascot.new = sounds, stops, old, new
    yield mascot
    window.close()


@pytest.mark.parametrize("app", ["octotap", "jellytimer", "narwhave", "manta-layers", "shrimpit", "reefkit"])
def test_changing_variant_ends_the_running_interaction_cleanly(label, app):
    label.set_mascot(label.old, f"{app}/default")
    click_label = lambda: QTest.mouseClick(label, Qt.MouseButton.LeftButton)  # noqa: E731
    click_label()
    click_label()  # fists and notes stack: the overlays really hold something
    label.set_mascot(label.new, f"{app}/other")  # a variant without any interaction of its own
    assert label.movie() is None and label._spin is None and not label._busy
    assert not label._movie_timer.isActive()
    assert label._overlay is None or label._overlay.fists == []
    assert label._notes is None or label._notes.notes == []
    assert label._swimmer is None or not label._swimmer.running
    assert label.pixmap().toImage() == label.new.toImage()  # the new still at once, never the old one again
    assert bool(label.stops) == (app in ("octotap", "jellytimer"))  # only a mascot with a sound cuts it
    sounds = list(label.sounds)
    click_label()
    assert label.sounds == sounds and label.movie() is None  # the new one only spins: no sound, no old animation
    assert label._spin is not None


def test_the_same_mascot_refreshed_keeps_its_effect_but_returns_to_the_new_picture(label):
    label.set_mascot(label.old, "jellytimer/default")
    QTest.mouseClick(label, Qt.MouseButton.LeftButton)
    label.set_mascot(label.new, "jellytimer/default")  # a refresh (update dot, greying), not another mascot
    assert label.movie() is not None and label.stops == []
    label._stop()
    assert label.pixmap().toImage() == label.new.toImage()


def test_a_cancelled_interaction_leaves_no_timer_to_fire_later(label):
    label.set_mascot(label.old, "jellytimer/default")
    QTest.mouseClick(label, Qt.MouseButton.LeftButton)
    label.set_mascot(label.new, "jellytimer/other")
    played = []
    label.played.connect(played.append)
    QTest.qWait(150)
    assert played == [] and label.pixmap().toImage() == label.new.toImage()
