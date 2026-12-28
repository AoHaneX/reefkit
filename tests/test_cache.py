"""Clearing the cache: what is given back, what is never touched, and the limits (links, files in use, folders that are
not ReefKit's). Everything happens in a temporary home folder."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from reefkit_launcher.core import cache
from reefkit_launcher.core.downloader import OWNER_MARKER, claim_folder
from reefkit_launcher.paths import AppPaths
from reefkit_launcher.ui import settings_page as settings_module
from reefkit_launcher.ui.settings_page import SettingsPage
from reefkit_launcher.ui.widgets import icon_epoch
from tests.test_ui_controller import wait_until


def write(path: Path, content: bytes = b"x" * 100) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def populate(paths: AppPaths) -> dict[str, list[Path]]:
    """A cache with something in every category, and next to it everything that must never be removed."""
    claim_folder(paths.downloads, trusted=True)
    catalog = paths.cache / "catalog"
    old = time.time() - 2 * cache.STALE_SECONDS
    stale = write(paths.cache / "catalog" / ".catalog.json.1.2.tmp")
    os.utime(stale, (old, old))
    return {
        "cleared": [
            write(paths.downloads / "Manta-1.0.0.zip.part", b"p" * 10),
            write(paths.downloads / "extract" / "deep" / "file.bin", b"e" * 20),
            write(paths.cache / "releases" / "AoHaneX__manta__latest.json", b"r" * 30),
            write(paths.cache / "history" / "AoHaneX__manta.json", b"h" * 40),
            write(catalog / "icons" / "manta-layers.png", b"i" * 50),
            write(catalog / "animations" / "clock.webp", b"a" * 60),
            write(paths.cache / "sounds" / "clock-1-50.wav", b"s" * 70),
            stale,
        ],
        "kept": [
            write(catalog / "catalog.json", b'{"last": "valid catalogue"}'),
            write(catalog / "meta.json", b"{}"),
            write(catalog / "secrets.json", b"{}"),
            write(catalog / "animations.json", b"{}"),
            write(catalog / ".fresh.tmp"),  # an atomic write that may be running right now
            write(paths.settings_file, b'{"favorites": ["manta-layers"]}'),
            write(paths.state_file, b'{"unlocked": {"mascot:x": "2026-01-01"}}'),
            write(paths.home / "backups" / "settings-before-import-1.json", b"{}"),
            write(paths.home / "developer.json", b"{}"),
            write(paths.apps / "manta-layers" / "versions" / "1.0.0" / "Manta.exe", b"MZ"),
            write(paths.apps / "manta-layers" / "versions" / "0.9.0" / "Manta.exe", b"MZ"),  # kept for « Restaurer »
            write(paths.logs / "launcher.log", b"log"),
            paths.downloads / OWNER_MARKER,
        ],
    }


@pytest.fixture
def home(tmp_path) -> AppPaths:
    paths = AppPaths(tmp_path / "home")
    paths.ensure()
    return paths


def test_everything_that_can_be_fetched_again_goes_and_everything_else_stays(home):
    files = populate(home)
    snapshot = {path: path.read_bytes() for path in files["kept"]}
    usage = {item.category.id: item for item in cache.measure(home)}
    assert usage["downloads"].size == 30 and usage["downloads"].files == 2
    assert usage["releases"].size == 70 and usage["images"].size == 50 and usage["media"].size == 130
    assert usage["leftovers"].files == 1  # only the stale temporary file, not the fresh one
    result = cache.clear(home)
    assert result.freed == 30 + 70 + 50 + 130 + 100 and result.removed == len(files["cleared"]) and result.skipped == 0
    assert not any(path.exists() for path in files["cleared"])
    assert {path: path.read_bytes() for path in files["kept"]} == snapshot  # not a byte changed, nothing removed
    assert not (home.downloads / "extract").exists()  # empty folders left behind go too
    assert home.downloads.is_dir() and (home.cache / "catalog").is_dir()  # but never the folders themselves
    assert all(item.size == 0 for item in cache.measure(home) if item.category.id != "leftovers")
    assert cache.clear(home) == cache.Cleared()  # nothing left: nothing to do, nothing raised


def test_a_category_can_be_cleared_alone(home):
    files = populate(home)
    result = cache.clear(home, only={"media"})
    assert result.freed == 130
    assert [path.exists() for path in files["cleared"]] == [True, True, True, True, True, False, False, True]


def test_a_downloads_folder_that_is_not_reefkits_is_never_emptied(tmp_path):
    paths = AppPaths(tmp_path / "profile")
    precious = write(paths.downloads / "photos.zip", b"precious")  # a folder someone else was already using
    assert not (paths.downloads / OWNER_MARKER).exists()  # ReefKit never marked it
    assert next(item for item in cache.measure(paths) if item.category.id == "downloads").size == 0
    assert cache.clear(paths).freed == 0 and precious.read_bytes() == b"precious"


def make_junction(link: Path, target: Path) -> bool:
    if sys.platform != "win32":
        return False
    done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, check=False)
    return done.returncode == 0


def test_a_link_is_never_followed_measured_or_removed(home, tmp_path):
    outside = tmp_path / "outside"
    victim = write(outside / "precious.txt", b"do not touch")
    link = home.cache / "catalog" / "icons" / "link"
    link.parent.mkdir(parents=True)
    if not make_junction(link, outside):
        try:
            os.symlink(outside, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            pytest.skip("cannot create a junction or a symbolic link here")
    assert cache.measure(home)[2].size == 0 and cache.measure(home)[2].files == 0  # the images category
    result = cache.clear(home)
    assert result.removed == 0
    assert victim.read_bytes() == b"do not touch" and outside.is_dir()
    assert link.exists()  # the link itself is not ours to remove either


@pytest.mark.parametrize("root", ["Downloads", "Cache/history"])
def test_a_link_at_the_root_of_a_category_is_left_alone_with_everything_behind_it(home, tmp_path, root):
    """The user's own Downloads folder, reached through a junction named like ours, is not ReefKit's to empty."""
    outside = tmp_path / "users-downloads"
    victim = write(outside / "tax-return.pdf", b"do not touch")
    link = home.home / root
    link.parent.mkdir(parents=True, exist_ok=True)
    for leftover in sorted(link.rglob("*"), reverse=True) if link.is_dir() else []:  # the fixture's empty folders
        leftover.unlink() if leftover.is_file() else leftover.rmdir()
    if link.is_dir():
        link.rmdir()
    if not make_junction(link, outside):
        try:
            os.symlink(outside, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            pytest.skip("cannot create a junction or a symbolic link here")
    write(outside / OWNER_MARKER, b"")  # even marked as ours (the marker is written through the link at startup)
    assert [item.files for item in cache.measure(home)] == [0, 0, 0, 0, 0]
    assert cache.clear(home).removed == 0 and victim.read_bytes() == b"do not touch"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows refuses to delete a file that is open")
def test_a_file_in_use_is_skipped_and_counted_never_forced(home):
    files = populate(home)
    busy = files["cleared"][5]  # an animation being played
    with busy.open("rb"):
        result = cache.clear(home)
        assert result.skipped == 1 and busy.exists()
        assert result.removed == len(files["cleared"]) - 1
    assert cache.clear(home).removed == 1  # once it is free, the next clearing takes it


def test_clearing_stops_when_cancelled(home):
    files = populate(home)
    cache.clear(home, cancelled=lambda: True)
    assert all(path.exists() for path in files["cleared"])


# --- the launcher ---------------------------------------------------------------------------------------------------


def test_the_launcher_measures_and_clears_in_the_background_and_keeps_what_matters(launcher):
    ctl = launcher()
    ctl.settings.check_updates_automatically = False
    files = populate(launcher.paths)
    assert ctl.cache_usage is None
    ctl.refresh_cache_usage()
    wait_until(lambda: ctl.cache_usage is not None)
    assert sum(item.size for item in ctl.cache_usage) == 30 + 70 + 50 + 130 + 100
    messages = []
    ctl.message.connect(lambda level, text: messages.append((level, text)))
    ctl.clean_cache()
    assert ctl.busy()  # a clearing blocks installations while it runs
    wait_until(lambda: not ctl.busy() and ctl.cache_usage is not None and sum(i.size for i in ctl.cache_usage) == 0)
    assert messages[0][0] == "info" and "libérés" in messages[0][1]
    assert not any(path.exists() for path in files["cleared"])
    assert all(path.exists() for path in files["kept"])
    assert json.loads(launcher.paths.settings_file.read_text(encoding="utf-8"))["favorites"] == ["manta-layers"]
    assert ctl.catalog.applications  # the catalogue in use is still there
    assert launcher().catalog.applications  # and after a restart too


def test_nothing_is_cleared_while_the_launcher_is_busy(launcher):
    ctl = launcher()
    files = populate(launcher.paths)
    messages = []
    ctl.message.connect(lambda level, text: messages.append((level, text)))
    ctl._checking = True
    ctl.clean_cache()
    ctl._checking = False
    assert messages and messages[0][0] == "error" and all(path.exists() for path in files["cleared"])


def test_a_check_waits_for_the_clearing_that_is_emptying_its_folders(launcher):
    ctl = launcher()
    messages = []
    ctl.message.connect(lambda level, text: messages.append((level, text)))
    ctl._cleaning = True
    ctl.check_updates(manual=False)  # the timer: silent
    assert not ctl._checking and not messages
    ctl.check_updates()  # a click: told why nothing happens
    ctl._cleaning = False
    assert not ctl._checking and messages == [("error", "Nettoyage du cache en cours : réessayez dans un instant.")]


def test_a_measure_asked_for_during_another_one_runs_again_so_the_figures_are_not_stale(launcher, monkeypatch):
    ctl = launcher()
    ctl.settings.check_updates_automatically = False
    populate(launcher.paths)
    measure, calls = cache.measure, []
    first, started, gate = measure(launcher.paths), threading.Event(), threading.Event()

    def slow_first(paths):
        calls.append(1)
        if len(calls) == 1:
            started.set()
            gate.wait(5)
            return first  # measured before the clearing below
        return measure(paths)

    monkeypatch.setattr(cache, "measure", slow_first)
    ctl.refresh_cache_usage()
    assert started.wait(5)
    cache.clear(launcher.paths)  # the figures change while the first measure is still running
    ctl.refresh_cache_usage()
    gate.set()
    wait_until(lambda: len(calls) == 2 and not ctl._measuring and ctl.cache_usage is not None)
    assert sum(item.size for item in ctl.cache_usage) == 0


def test_a_cache_that_cannot_be_measured_stops_saying_it_is_being_calculated(launcher, monkeypatch, qapp):
    ctl = launcher()
    ctl.settings.check_updates_automatically = False

    def broken(paths):
        raise OSError("disk gone")

    monkeypatch.setattr(cache, "measure", broken)
    changed = []
    ctl.cache_changed.connect(lambda: changed.append(1))
    page = SettingsPage(ctl)
    page.show()
    wait_until(lambda: changed)
    assert ctl.cache_usage is None and page.cache_total.text() == "calcul impossible" and not page.clean.isEnabled()
    page.deleteLater()


def test_clearing_the_pictures_reloads_them_on_screen(launcher):
    ctl = launcher()
    ctl.settings.check_updates_automatically = False
    populate(launcher.paths)
    before = icon_epoch()
    ctl.clean_cache({"images"})
    wait_until(lambda: not ctl.busy())
    assert icon_epoch() > before  # the pictures are drawn again, from the bundled set until the next refresh


def test_the_settings_page_lists_the_cache_and_asks_before_clearing(launcher, monkeypatch, qapp):
    ctl = launcher()
    ctl.settings.check_updates_automatically = False
    files = populate(launcher.paths)
    page = SettingsPage(ctl)
    assert page.cache_total.text() == "calcul en cours…" and not page.clean.isEnabled()
    page.show()
    wait_until(lambda: ctl.cache_usage is not None)
    assert page.cache_total.text().startswith("380 o")
    assert page.cache_rows["downloads"].text() == "30 o" and page.clean.isEnabled()
    asked = []
    answer = {"value": settings_module.QMessageBox.StandardButton.No}
    monkeypatch.setattr(
        settings_module.QMessageBox,
        "question",
        staticmethod(lambda parent, title, text: asked.append(text) or answer["value"]),
    )
    page.clean.click()
    assert "Informations de versions" in asked[0] and "dernier catalogue valide" in asked[0]
    assert all(path.exists() for path in files["cleared"])  # « Non »
    answer["value"] = settings_module.QMessageBox.StandardButton.Yes
    page.clean.click()
    wait_until(lambda: not ctl.busy() and page.cache_rows["downloads"].text() == "0 o")
    assert not page.clean.isEnabled() and not files["cleared"][0].exists()
    page.deleteLater()
