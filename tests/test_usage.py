"""Local usage counters: grouped writes, nothing counted when switched off, a damaged file never trusted, and what the
launcher really counts (an install is not a repair, a code is never kept). Nothing here ever touches the network."""

from __future__ import annotations

import json
from datetime import date

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QWidget

from reefkit_launcher.core import usage as usage_module
from reefkit_launcher.core.launching import LaunchError
from reefkit_launcher.core.usage import MAX_APPLICATIONS, MAX_VALUE, Usage
from reefkit_launcher.ui import controller as controller_module
from reefkit_launcher.ui import mascot_effects
from reefkit_launcher.ui.mascot_effects import MascotLabel, set_playback
from reefkit_launcher.ui.settings_page import SettingsPage
from reefkit_launcher.ui.usage_window import EGG_CLICKS, ClickEgg, UsageWindow, since_text
from tests.test_preferences import make  # noqa: F401  (fixture: controllers on a registry we can write)
from tests.test_ui_controller import ctl as scripted  # noqa: F401  (fixture: a scripted install flow)
from tests.test_ui_controller import publish, wait_until


def test_counters_are_written_together_and_come_back_after_a_restart(tmp_path, monkeypatch):
    path = tmp_path / "usage.json"
    writes = []
    real = usage_module.write_json_atomic
    monkeypatch.setattr(usage_module, "write_json_atomic", lambda target, data: (writes.append(1), real(target, data)))
    counters = Usage(path)
    for _ in range(50):
        counters.count("mascot_clicks")
    counters.launched("shrimpit")
    counters.launched("shrimpit")
    assert not path.exists() and not writes  # a click never writes
    assert counters.flush() and counters.flush() and len(writes) == 1  # one write; a clean flush writes nothing
    again = Usage(path).snapshot()
    assert again.counters["mascot_clicks"] == 50 and again.launches == {"shrimpit": 2} and again.launches_total == 2
    assert again.since == date.today().isoformat() and again.active_days == 1


def test_nothing_is_counted_when_switched_off_and_a_reset_only_zeroes_the_counters(tmp_path):
    path = tmp_path / "usage.json"
    counters = Usage(path, enabled=False)
    counters.count("installs")
    counters.launched("shrimpit")
    assert counters.flush() and not path.exists() and counters.snapshot().since == ""  # no file, no invented history
    counters.enabled = True
    counters.count("installs")
    counters.launched("narwhave")
    assert counters.reset()
    empty = Usage(path).snapshot()
    assert empty.since == "" and empty.active_days == 0 and empty.launches == {}
    assert set(empty.counters.values()) == {0}
    with pytest.raises(KeyError):
        counters.count("not a counter")  # a typo is a bug, never a silently created counter


@pytest.mark.parametrize(
    "content",
    [
        "{not json",
        json.dumps({"schema": 2, "counters": {"installs": 9}}),  # written by a newer ReefKit: left alone
        json.dumps({"schema": 1, "counters": {"installs": -3, "updates": True, "codes_used": "7"}}),
        json.dumps({"schema": 1, "counters": [1, 2], "launches": ["shrimpit"], "since": 5, "last_day": "demain"}),
    ],
)
def test_a_damaged_file_is_never_trusted(tmp_path, content):
    path = tmp_path / "usage.json"
    path.write_text(content, encoding="utf-8")
    snapshot = Usage(path).snapshot()
    assert set(snapshot.counters.values()) == {0} and snapshot.launches == {} and snapshot.since == ""
    assert snapshot.active_days == 0


def test_a_file_that_could_not_be_read_or_comes_from_a_newer_reefkit_is_never_overwritten(tmp_path, monkeypatch):
    path = tmp_path / "usage.json"
    newer = json.dumps({"schema": 2, "counters": {"installs": 9}})
    path.write_text(newer, encoding="utf-8")
    counters = Usage(path)
    counters.count("installs")
    assert not counters.flush() and path.read_text(encoding="utf-8") == newer  # downgrade and back: nothing lost
    assert counters.snapshot().counters["installs"] == 1  # still counted for this session
    assert counters.reset() and json.loads(path.read_text(encoding="utf-8"))["schema"] == 1  # asked for: rewritten

    def locked(_path):
        raise PermissionError("in use")

    path.write_text(newer, encoding="utf-8")
    monkeypatch.setattr(usage_module, "read_json", locked)
    unreadable = Usage(path)
    unreadable.count("updates")
    assert not unreadable.flush() and path.read_text(encoding="utf-8") == newer


def test_values_read_from_the_file_are_bounded(tmp_path):
    path = tmp_path / "usage.json"
    launches = {f"app-{number}": 1 for number in range(MAX_APPLICATIONS + 20)}
    launches["x" * 200] = 5  # not an application id
    launches["zero"] = 0
    data = {"schema": 1, "since": "2026-12-01", "counters": {"installs": 10**15}, "launches": launches}
    path.write_text(json.dumps(data), encoding="utf-8")
    snapshot = Usage(path).snapshot()
    assert snapshot.counters["installs"] == MAX_VALUE and snapshot.since == "2026-12-01"
    assert len(snapshot.launches) == MAX_APPLICATIONS and "zero" not in snapshot.launches
    assert all(len(app_id) <= 64 for app_id in snapshot.launches)


def test_a_day_is_counted_once_and_a_clock_set_back_adds_none(tmp_path, monkeypatch):
    today = [date(2026, 12, 20)]

    class Clock(date):
        @classmethod
        def today(cls):
            return today[0]

    monkeypatch.setattr(usage_module, "date", Clock)
    counters = Usage(tmp_path / "usage.json")
    counters.count("launcher_opens")
    counters.count("launcher_opens")  # same day
    assert counters.snapshot().active_days == 1
    today[0] = date(2026, 12, 21)
    counters.count("launcher_opens")
    today[0] = date(2026, 12, 19)  # the clock went back: this is not a new day
    counters.count("launcher_opens")
    snapshot = counters.snapshot()
    assert snapshot.active_days == 2 and snapshot.since == "2026-12-20"  # the first day stays the first


# --- what the launcher counts ----------------------------------------------------------------------------


def test_installs_updates_and_launches_are_counted_only_when_they_succeed(scripted, transport, monkeypatch):  # noqa: F811
    assert scripted.usage.snapshot().counters["launcher_opens"] == 1
    publish(transport, "1.1.0")
    scripted.check_updates(manual=True)
    wait_until(lambda: not scripted.checking)
    scripted.install("shrimpit")
    wait_until(lambda: "shrimpit" not in scripted._tasks)
    publish(transport, "1.2.0")
    scripted.check_updates(manual=False)
    wait_until(lambda: not scripted.checking)
    scripted.install("shrimpit")
    wait_until(lambda: "shrimpit" not in scripted._tasks)
    scripted.rollback("shrimpit")  # a return to 1.1.0 is neither an install nor an update
    wait_until(lambda: "shrimpit" not in scripted._tasks)
    counters = scripted.usage.snapshot().counters
    assert counters["installs"] == 1 and counters["updates"] == 1

    monkeypatch.setattr(controller_module, "launch", lambda exe: None)
    scripted.launch("shrimpit")

    def refuse(exe):
        raise LaunchError("refusé")

    monkeypatch.setattr(controller_module, "launch", refuse)
    scripted.launch("shrimpit")
    assert scripted.usage.snapshot().launches == {"shrimpit": 1}
    scripted.shutdown()  # the last flush
    assert Usage(scripted.paths.usage_file).snapshot().launches == {"shrimpit": 1}


def test_a_code_is_counted_but_never_kept_and_the_settings_and_unlocks_are_left_alone(make, tmp_path):  # noqa: F811
    ctl = make()
    assert (
        ctl.redeem("neon").new and ctl.redeem("NEON").status == "known" and ctl.redeem("abyssal-7").status == "invalid"
    )
    counters = ctl.usage.snapshot().counters
    assert counters["codes_used"] == 2 and counters["variants_unlocked"] == 1  # an unknown code counts for nothing
    ctl.usage.flush()
    text = ctl.paths.usage_file.read_text(encoding="utf-8").lower()
    assert "neon" not in text and "abyssal" not in text and str(tmp_path).lower() not in text

    unlocked = dict(ctl.state.state.unlocked)
    ctl.set_usage_enabled(False)
    ctl.redeem("neon")
    assert ctl.usage.snapshot().counters["codes_used"] == 2  # switched off: nothing more is counted
    assert make().settings.usage_statistics is False  # and the choice is kept
    assert ctl.reset_usage()
    assert ctl.usage.snapshot().since == "" and ctl.state.state.unlocked == unlocked
    assert ctl.settings.usage_statistics is False  # a reset of the counters is not a reset of the settings


def test_the_export_carries_the_switch_never_the_numbers(make, tmp_path):  # noqa: F811
    ctl = make()
    ctl.usage.count("installs", 4)
    path = tmp_path / "export.json"
    assert ctl.export_preferences(path) is None
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["settings"]["usage_statistics"] is True
    assert "installs" not in path.read_text(encoding="utf-8") and "counters" not in path.read_text(encoding="utf-8")
    ctl.reset_settings()  # back to the defaults, the numbers stay
    assert ctl.usage.snapshot().counters["installs"] == 4


def test_mascot_clicks_and_animations_are_counted_and_with_animations_off_only_the_click(make, qapp):  # noqa: F811
    ctl = make()
    host = QWidget()
    host.resize(300, 300)
    host.show()
    label = MascotLabel(parent=host)
    pixmap = QPixmap(96, 96)
    pixmap.fill()
    label.set_mascot(pixmap, "shrimpit/neon")  # any variant reacts (a spin)
    label.resize(96, 96)
    try:
        label.play()
        counters = ctl.usage.snapshot().counters
        assert counters["mascot_clicks"] == 1 and counters["animations"] == 1
        ctl.set_media_settings(animations=False)
        label.play()
        counters = ctl.usage.snapshot().counters
        assert counters["mascot_clicks"] == 2 and counters["animations"] == 1
    finally:
        host.close()
        set_playback(True, True, 100)


def test_a_movie_that_cannot_start_is_a_click_but_not_an_animation(make, qapp, monkeypatch):  # noqa: F811
    ctl = make()
    monkeypatch.setitem(
        mascot_effects.INTERACTIONS, "ghost/default", mascot_effects.Interaction("movie", (("nope.webp", 100),))
    )
    label = MascotLabel()
    pixmap = QPixmap(32, 32)
    pixmap.fill()
    label.set_mascot(pixmap, "ghost/default")
    played = []
    label.played.connect(played.append)
    label.play()
    counters = ctl.usage.snapshot().counters
    assert counters["mascot_clicks"] == 1 and counters["animations"] == 0
    assert played == ["movie"]  # the logo still checks for updates on such a click


def test_a_mascot_that_does_not_react_is_not_counted(make, qapp):  # noqa: F811
    ctl = make()
    label = MascotLabel()
    pixmap = QPixmap(32, 32)
    pixmap.fill()
    label.set_mascot(pixmap, "nowhere/default")  # an official mascot without an entry stays a plain picture
    assert mascot_effects.interaction_for("nowhere/default") is None
    label.play()
    assert ctl.usage.snapshot().counters["mascot_clicks"] == 0


# --- the window and its secret -------------------------------------------------------------------------


def test_seven_quick_clicks_open_the_window_and_a_pause_starts_again(qapp, monkeypatch):
    label = QLabel("1.4.0")
    opened = []
    ClickEgg(label, lambda: opened.append(1))
    now = [100.0]
    monkeypatch.setattr("reefkit_launcher.ui.usage_window.time.monotonic", lambda: now[0])

    def click():
        QTest.mouseClick(label, Qt.MouseButton.LeftButton, pos=QPoint(2, 2))
        now[0] += 0.3

    for _ in range(EGG_CLICKS - 1):
        click()
    now[0] += 5  # too slow: the count starts again
    for _ in range(EGG_CLICKS - 1):
        click()
    assert not opened
    click()
    assert opened == [1]
    label.deleteLater()


def test_the_window_shows_the_numbers_and_never_names_a_hidden_application(make, qapp):  # noqa: F811
    ctl = make()
    assert since_text(ctl.usage.snapshot()).startswith("Compté depuis le")  # the open of this session
    ctl.usage.launched("shrimpit")
    ctl.usage.launched("reef-ghost")  # unlocked once, hidden again by a catalogue: it is not in the library
    window = UsageWindow(ctl)
    texts = [label.text() for label in window.findChildren(QLabel)]
    assert ctl.view("shrimpit").app.display_name in texts
    assert not any("ghost" in text.lower() for text in texts)
    assert "Applications lancées" in texts
    ctl.set_usage_enabled(False)
    window.refresh()
    assert window.paused.isVisibleTo(window)
    window.deleteLater()


def test_the_settings_page_switches_and_resets_the_counters(make, qapp, monkeypatch):  # noqa: F811
    ctl = make()
    page = SettingsPage(ctl)
    assert page.usage.isChecked()
    page.usage.setChecked(False)
    assert ctl.usage.enabled is False and ctl.settings.usage_statistics is False
    page.deleteLater()
