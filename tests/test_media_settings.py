"""« Animations et sons »: the mascots' animations and sounds can be switched off or turned down, at once, without
touching anything else (progress indicators, the logo's update check) and without the Windows volume."""

from __future__ import annotations

import json
import sys
import wave
from array import array
from pathlib import Path

import pytest
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QWidget

from reefkit_launcher.core import preferences, sounds
from reefkit_launcher.core.storage import Settings
from reefkit_launcher.paths import asset
from reefkit_launcher.ui import mascot_effects
from reefkit_launcher.ui.main_window import MainWindow
from reefkit_launcher.ui.mascot_effects import OFF, MascotLabel, playback, set_playback
from reefkit_launcher.ui.settings_page import SettingsPage
from tests.test_ui_controller import wait_until

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="winsound")


def mascot(variant: str, host: QWidget) -> MascotLabel:
    label = MascotLabel(parent=host)
    pixmap = QPixmap(96, 96)
    pixmap.fill()
    label.set_mascot(pixmap, variant)
    label.resize(96, 96)
    return label


@pytest.fixture
def host(qapp):
    window = QWidget()
    window.resize(500, 400)
    window.show()
    yield window
    window.close()


def heard(asked) -> list[str]:
    """The files Windows was asked to play (a purge, ``None``, is not a sound)."""
    return [Path(args[0]).name for args in asked if args[0]]


def peak(path: Path) -> int:
    with wave.open(str(path)) as source:
        samples = array("h")
        samples.frombytes(source.readframes(source.getnframes()))
    return max(abs(sample) for sample in samples)


def write_wav(path: Path, samples: array, width: int = 2) -> Path:
    with wave.open(str(path), "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(width)
        target.setframerate(8000)
        target.writeframes(samples.tobytes())
    return path


# --- the sound file at a lower volume -------------------------------------------------------------------------------


def test_a_quieter_copy_is_scaled_kept_once_and_never_touches_the_source(tmp_path):
    source = write_wav(tmp_path / "beep.wav", array("h", [0, 20000, -20000, 1000]))
    folder = tmp_path / "cache"
    assert sounds.scaled_copy(source, 100, folder) == source  # full volume: the file itself, nothing written
    assert not folder.exists()
    half = sounds.scaled_copy(source, 50, folder)
    assert half.parent == folder and peak(half) == pytest.approx(20000 * 0.25, rel=0.01)
    assert peak(source) == 20000
    third = sounds.scaled_copy(source, 30, folder)
    assert peak(third) == pytest.approx(20000 * 0.09, rel=0.01)
    assert sorted(item.name for item in folder.iterdir()) == [third.name]  # one copy per sound, the latest volume
    assert sounds.scaled_copy(source, 0, folder) is None


def test_a_sound_that_cannot_be_scaled_is_silent_rather_than_louder_than_asked(tmp_path):
    folder = tmp_path / "cache"
    wide = write_wav(tmp_path / "wide.wav", array("i", [1, 2, 3]), width=4)
    assert sounds.scaled_copy(wide, 50, folder) is None and sounds.scaled_copy(wide, 100, folder) == wide
    broken = tmp_path / "broken.wav"
    broken.write_bytes(b"RIFF....nope")
    assert sounds.scaled_copy(broken, 50, folder) is None
    assert sounds.scaled_copy(tmp_path / "missing.wav", 50, folder) is None
    eight = write_wav(tmp_path / "eight.wav", array("B", [128, 255, 0]), width=1)
    quiet = sounds.scaled_copy(eight, 50, folder)
    with wave.open(str(quiet)) as result:
        assert list(result.readframes(3)) == [128, 128 + int(127 * 0.25), 128 - int(128 * 0.25)]


def test_a_sound_whose_header_announces_more_than_it_holds_is_still_scaled_to_what_it_holds(tmp_path):
    source = write_wav(tmp_path / "lying.wav", array("h", [0, 20000, -20000, 1000]))
    raw = bytearray(source.read_bytes())
    start = raw.index(b"data") + 4
    raw[start : start + 4] = (0xFFFFFFF0).to_bytes(4, "little")  # the size of the data chunk
    source.write_bytes(bytes(raw))
    quiet = sounds.scaled_copy(source, 50, tmp_path / "cache")
    assert quiet is not None and peak(quiet) == pytest.approx(20000 * 0.25, rel=0.01)


@windows_only
def test_the_volume_applies_to_every_sound_played_and_zero_or_off_plays_nothing(quiet_playback, tmp_path):
    folder = tmp_path / "sounds"
    original = asset("mascots", "punch.wav")
    set_playback(True, True, 100, folder)
    mascot_effects.play_sound("punch.wav")
    assert Path(quiet_playback[-1][0]) == original
    set_playback(True, True, 40, folder)
    mascot_effects.play_sound("punch.wav")
    quiet = Path(quiet_playback[-1][0])
    assert quiet.parent == folder and peak(quiet) == pytest.approx(peak(original) * 0.16, rel=0.02)
    mascot_effects.play_sound(str(quiet))  # a downloaded sound is an absolute path: same treatment
    before = len(heard(quiet_playback))
    set_playback(True, True, 0, folder)
    mascot_effects.play_sound("punch.wav")
    set_playback(True, False, 100, folder)
    mascot_effects.play_sound("punch.wav")
    assert len(heard(quiet_playback)) == before and not list(folder.glob("punch-*-0.wav"))


# --- the click on a mascot ------------------------------------------------------------------------------------------


def test_with_the_animations_off_a_click_starts_nothing_but_the_sound(host, monkeypatch):
    sounds_asked = []
    monkeypatch.setattr(mascot_effects, "play_sound", sounds_asked.append)
    set_playback(False, True, 100)
    for variant in (
        "octotap/default",
        "jellytimer/default",
        "shrimpit/default",
        "reefkit/default",
        "manta-layers/default",
        "narwhave/default",
        "octotap/some-variant",  # a variant without a behaviour of its own spins: not when it is off
    ):
        label = mascot(variant, host)
        played = []
        label.played.connect(played.append)
        label.play()
        assert played == [OFF], variant  # still a click: the logo checks for updates
        assert label.movie() is None and not label._busy and not label._movie_timer.isActive()
        assert label._spin is None and label._overlay is None and label._swimmer is None and label._notes is None
        assert label.findChildren(QWidget) == []  # no overlay was even built
    assert sounds_asked == ["punch.wav", "clock.wav"]  # the effects that have one
    set_playback(False, False, 100)
    mascot("octotap/default", host).play()
    assert sounds_asked == ["punch.wav", "clock.wav"]  # sounds off too: a silent, motionless click


def test_switching_the_animations_off_ends_an_effect_in_progress_at_once(host):
    clock = mascot("jellytimer/default", host)
    punch = mascot("octotap/default", host)
    clock.play()
    punch.play()
    assert clock.movie() is not None and punch._overlay.fists
    set_playback(False, True, 100)
    assert clock.movie() is None and not clock._busy and not clock._movie_timer.isActive()
    assert not punch._overlay.fists and not punch._overlay.isVisible()
    assert clock.pixmap() is not None and not clock.pixmap().isNull()  # back to the resting picture


def test_switching_them_back_on_needs_no_restart(host):
    set_playback(False, True, 100)
    label = mascot("jellytimer/default", host)
    label.play()
    assert label.movie() is None
    set_playback(True, True, 100)
    label.play()
    assert label.movie() is not None


# --- the launcher: settings, logo, persistence ----------------------------------------------------------------------


def test_the_logo_still_checks_for_updates_with_the_animations_off(launcher, monkeypatch):
    ctl = launcher()
    window = MainWindow(ctl, QIcon())
    try:
        checks = []
        monkeypatch.setattr(ctl, "check_updates", lambda manual=True: checks.append(manual))
        ctl.set_media_settings(animations=False)
        window.sidebar.findChild(MascotLabel, "brandLogo").play()
        assert checks == [True]
    finally:
        window.close()


def test_the_choices_are_saved_applied_at_once_and_restored_by_a_reset(launcher):
    ctl = launcher()
    assert (playback().animations, playback().sounds, playback().volume) == (True, True, 100)
    ctl.set_media_settings(animations=False, volume=35)
    assert (playback().animations, playback().sounds, playback().volume) == (False, True, 35)
    assert playback().folder == ctl.paths.cache / "sounds"
    saved = json.loads(ctl.paths.settings_file.read_text(encoding="utf-8"))
    assert saved["mascot_animations"] is False and saved["sound_volume"] == 35 and saved["sound_effects"] is True
    ctl.set_media_settings(volume=500)  # out of range: clamped, never stored as is
    assert ctl.settings.sound_volume == 100
    ctl.set_media_settings(volume=35)
    restarted = launcher()
    assert (playback().animations, playback().volume) == (False, 35)  # read back from the disk at start-up
    restarted.reset_media_settings()
    assert (playback().animations, playback().sounds, playback().volume) == (True, True, 100)
    assert Settings.load(ctl.paths.settings_file).sound_volume == 100


def test_a_settings_file_of_version_1_3_0_keeps_the_animations_and_sounds_on(launcher):
    launcher.paths.settings_file.write_text(json.dumps({"close_to_tray": True}), encoding="utf-8")
    launcher()
    assert (playback().animations, playback().sounds, playback().volume) == (True, True, 100)
    assert Settings.load(launcher.paths.settings_file).close_to_tray


def test_the_general_reset_brings_the_effects_back_too(launcher):
    ctl = launcher()
    ctl.set_media_settings(animations=False, sounds=False, volume=10)
    ctl.reset_settings()
    assert (playback().animations, playback().sounds, playback().volume) == (True, True, 100)


@windows_only
def test_the_settings_page_drives_the_choices_and_the_test_button(launcher, quiet_playback):
    ctl = launcher()
    page = SettingsPage(ctl)
    page.show()
    page.animations.setChecked(False)
    assert not ctl.settings.mascot_animations and not playback().animations
    page.volume.setValue(20)  # a key press or the wheel: saved as it changes
    assert ctl.settings.sound_volume == 20 and page.volume_value.text() == "20 %"
    page.volume_test.click()
    tested = Path(quiet_playback[-1][0])
    assert tested.parent == ctl.paths.cache / "sounds"  # the test sound is played at the chosen volume
    page.sounds.setChecked(False)
    assert not page.volume.isEnabled() and not page.volume_test.isEnabled()
    heard_before = len(heard(quiet_playback))
    ctl.play_test_sound()
    assert len(heard(quiet_playback)) == heard_before  # off: not even the test is heard
    page._reset_media()
    assert page.animations.isChecked() and page.sounds.isChecked() and page.volume.value() == 100
    assert page.volume.isEnabled() and ctl.settings.sound_volume == 100
    page.deleteLater()


def test_the_choices_travel_in_the_preferences_file_with_a_valid_volume_only(launcher, tmp_path):
    ctl = launcher()
    ctl.set_media_settings(sounds=False, volume=45)
    path = tmp_path / "export.json"
    assert ctl.export_preferences(path) is None
    exported = json.loads(path.read_text(encoding="utf-8"))["settings"]
    assert exported["sound_effects"] is False and exported["sound_volume"] == 45 and "mascot_animations" in exported
    ctl.reset_media_settings()
    assert ctl.apply_import(ctl.prepare_import(path)) is None
    assert (playback().sounds, playback().volume) == (False, 45)  # applied to the running launcher, not only saved
    for bad in (120, -1, "loud", True, 3.5):
        path.write_text(
            json.dumps({"format": preferences.FORMAT, "schema": 1, "settings": {"sound_volume": bad}}),
            encoding="utf-8",
        )
        with pytest.raises(preferences.PreferencesError):
            ctl.prepare_import(path)


def test_nothing_is_scheduled_for_a_click_while_the_effects_are_off(host, monkeypatch):
    """No decoding either: the movie file is never even opened."""
    opened = []
    monkeypatch.setattr(mascot_effects, "QMovie", lambda *args: opened.append(args))
    set_playback(False, False, 100)
    label = mascot("shrimpit/default", host)
    for _ in range(3):
        label.play()
    wait_until(lambda: True)
    assert opened == []
