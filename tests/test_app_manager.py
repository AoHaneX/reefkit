"""Context menus, sidebar order, running instances, version history and uninstall.

Processes are fake (never a real program is closed), uninstalls run in temporary folders, and the
confirmation dialogs are replaced by scripted answers.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from reefkit_launcher.core import versions
from reefkit_launcher.core.detection import Installation, Probes
from reefkit_launcher.core.github import API, GitHubClient, history_version, parse_history, sort_history
from reefkit_launcher.core.installer import AppRunning
from reefkit_launcher.core.library import menu_items, move, ordered_ids
from reefkit_launcher.core.processes import (
    ProcessInfo,
    ProcessProbe,
    close_gracefully,
    force_close,
    instances,
    still_running,
)
from reefkit_launcher.core.storage import InstallRecord, Settings, StateStore
from reefkit_launcher.core.uninstall import TRASH_PREFIX, Uninstaller, UninstallUnsupported
from reefkit_launcher.paths import AppPaths
from reefkit_launcher.ui import controller as controller_module
from reefkit_launcher.ui import dialogs
from reefkit_launcher.ui.controller import Controller
from tests.conftest import response, serve_release
from tests.test_installer import build_release
from tests.test_ui_controller import LATEST, MANTA, wait_until

NO_SYSTEM = Probes(uninstall_entries=lambda a, k: [], file_version=lambda p: None, expand=lambda p: "Z:/none")
HISTORY_URL = f"{API}/repos/AoHaneX/Shrimp-it/releases?per_page=100"


# --- fake processes ---------------------------------------------------------------------------------


class FakeSystem:
    """A scripted process table: ``post_close`` ends a process unless it refuses; nothing real is touched."""

    def __init__(self) -> None:
        self.table: list[tuple[int, Path, int]] = []
        self.refuse: set[int] = set()  # ignore WM_CLOSE (e.g. a "save?" prompt)
        self.windowless: set[int] = set()
        self.closed_requests: list[int] = []
        self.terminated: list[int] = []

    def probe(self) -> ProcessProbe:
        return ProcessProbe(
            snapshot=lambda: list(self.table),
            post_close=self.post_close,
            terminate=self.terminate,
            sleep=lambda seconds: None,
        )

    def add(self, pid: int, exe: Path, created: int = 1) -> None:
        self.table.append((pid, exe, created))

    def post_close(self, pid: int, exe: Path, created: int) -> int:
        if not any(row == (pid, exe, created) for row in self.table):
            return 0  # like the real one: never a request to another process
        self.closed_requests.append(pid)
        if pid in self.windowless:
            return 0
        if pid not in self.refuse:
            self.table = [row for row in self.table if row[0] != pid]
        return 1

    def terminate(self, pid: int, exe: Path, created: int) -> bool:
        if not any(row == (pid, exe, created) for row in self.table):
            return False
        self.terminated.append(pid)
        self.table = [row for row in self.table if row[0] != pid]
        return True


def installation(exe: Path, kind: str = "portable") -> Installation:
    return Installation(kind, exe, "1.0.0", exe.parent, "test")


# --- processes (no Qt) -------------------------------------------------------------------------------


def test_instances_none_one_three_and_homonyms(tmp_path):
    exe = tmp_path / "Apps" / "shrimpit" / "ShrimpIt.exe"
    other = tmp_path / "Elsewhere" / "ShrimpIt.exe"  # same file name, another program: never matched
    installed = {"shrimpit": installation(exe), "narwhave": None}
    assert instances(installed, []) == {}
    assert len(instances(installed, [(1, exe, 10)])["shrimpit"]) == 1
    table = [(1, exe, 10), (2, Path(str(exe).upper()), 11), (3, exe, 12), (4, other, 13)]
    found = instances(installed, table)
    assert [p.pid for p in found["shrimpit"]] == [1, 2, 3]  # case-insensitive Windows paths


def test_reused_pid_is_never_touched():
    exe = Path("C:/Apps/ShrimpIt.exe")
    system = FakeSystem()
    system.add(7, exe, created=200)  # pid 7 now belongs to a newer process
    assert still_running([ProcessInfo(7, exe, 100)], system.probe()) == []
    result = close_gracefully([ProcessInfo(7, exe, 100)], system.probe())
    assert system.closed_requests == [] and result.complete


def test_close_gracefully_then_force_only_the_refusing_one():
    exe = Path("C:/Apps/ShrimpIt.exe")
    system = FakeSystem()
    for pid in (1, 2, 3):
        system.add(pid, exe, pid)
    system.refuse.add(2)
    targets = [ProcessInfo(pid, exe, pid) for pid in (1, 2, 3)]
    result = close_gracefully(targets, system.probe(), timeout=1)
    assert [p.pid for p in result.closed] == [1, 3] and [p.pid for p in result.remaining] == [2]
    assert system.terminated == []  # never forced without a second confirmation
    forced = force_close(result.remaining, system.probe())
    assert forced.complete and system.terminated == [2]


def test_windowless_process_and_instance_ending_meanwhile():
    exe = Path("C:/Apps/ShrimpIt.exe")
    system = FakeSystem()
    system.add(1, exe, 1)
    system.windowless.add(1)
    targets = [ProcessInfo(1, exe, 1), ProcessInfo(9, exe, 9)]  # 9 ended before the confirmation
    sleeps = []
    probe = system.probe()
    probe = ProcessProbe(probe.snapshot, probe.post_close, probe.terminate, sleeps.append)
    result = close_gracefully(targets, probe, timeout=10)
    assert [p.pid for p in result.no_window] == [1] and [p.pid for p in result.remaining] == [1]
    assert ProcessInfo(9, exe, 9) in result.closed and 9 not in system.closed_requests
    assert sleeps == []  # nothing was asked, so nothing to wait for (no 10 s pause)


def test_post_close_only_reaches_the_expected_process():
    exe = Path("C:/Apps/ShrimpIt.exe")
    system = FakeSystem()
    system.add(4, exe, created=50)
    assert system.post_close(4, exe, 49) == 0 and system.closed_requests == []  # pid reused meanwhile
    assert system.post_close(4, Path("C:/Other/App.exe"), 50) == 0


def test_terminate_refuses_a_process_that_is_not_the_expected_one():
    exe = Path("C:/Apps/ShrimpIt.exe")
    system = FakeSystem()
    system.add(5, Path("C:/Other/Thing.exe"), 5)
    assert not system.terminate(5, exe, 5)
    result = force_close([ProcessInfo(5, exe, 5)], system.probe())
    assert system.terminated == [] and result.complete  # not "ours": it was never a target


# --- sidebar order (no Qt) ----------------------------------------------------------------------------


def test_order_moves_never_lose_nor_duplicate():
    order = ["shrimpit", "manta-layers", "narwhave", "squidlink"]
    assert move(order, "squidlink", 1) == ["shrimpit", "squidlink", "manta-layers", "narwhave"]
    assert move(order, "shrimpit", 2) == ["manta-layers", "narwhave", "shrimpit", "squidlink"]
    assert move(order, "shrimpit", 99) == ["manta-layers", "narwhave", "squidlink", "shrimpit"]
    assert move(order, "unknown", 0) == order


@pytest.mark.parametrize(
    ("saved", "expected"),
    [
        (["b", "a"], ["b", "a", "c"]),  # a new application is appended, the custom order is kept
        (["gone", "c", "c", 3, None, "a"], ["c", "a", "b"]),  # removed ids, duplicates and garbage ignored
        ("corrupted", ["a", "b", "c"]),
        ([], ["a", "b", "c"]),
    ],
)
def test_saved_order_is_robust(saved, expected):
    assert ordered_ids(saved, ["a", "b", "c"]) == expected


# --- version history (no Qt) ---------------------------------------------------------------------------


def test_history_order_and_formats():
    data = [
        {"tag_name": "v1.9.0", "published_at": "2026-01-01"},
        {"tag_name": "v1.10.0", "published_at": "2026-02-01"},
        {"tag_name": "v1.2", "published_at": "2025-01-01"},
        {"tag_name": "v1.2.1", "published_at": "2025-02-01"},
        {"tag_name": "v2.0.0-beta.1", "prerelease": True},
        {"tag_name": "v2.0.0", "draft": True},  # drafts are never shown
        {"tag_name": "nightly"},  # not a version
        {"tag_name": "v1.0", "body": None},
    ]
    entries = parse_history(data)
    assert [e.version for e in entries] == ["2.0.0-beta.1", "1.10.0", "1.9.0", "1.2.1", "1.2", "1.0"]
    assert versions.is_newer("1.10.0", "1.9.0")
    assert entries[-1].body == "" and entries[0].prerelease
    assert history_version("v1.2.3/../x") is None


def test_history_cache_offline_and_errors(tmp_path, transport):
    from reefkit_launcher.core.http import NetworkError

    client = GitHubClient(transport, tmp_path / "cache")
    transport.routes[HISTORY_URL] = response(200, [{"tag_name": "v1.0.0", "body": "## Notes"}], {"ETag": '"x"'})
    first = client.fetch_history("AoHaneX/Shrimp-it")
    assert [e.version for e in first.entries] == ["1.0.0"] and not first.from_cache
    transport.routes[HISTORY_URL] = NetworkError("offline")
    offline = client.fetch_history("AoHaneX/Shrimp-it")
    assert offline.from_cache and offline.error is not None and offline.entries == first.entries
    transport.routes[HISTORY_URL] = response(429, {}, {"Retry-After": "60"})
    limited = GitHubClient(transport, tmp_path / "cache").fetch_history("AoHaneX/Shrimp-it")
    assert limited.from_cache and limited.entries == first.entries
    empty = GitHubClient(transport, tmp_path / "other").fetch_history("AoHaneX/Shrimp-it")
    assert empty.entries == [] and empty.error is not None
    transport.routes[HISTORY_URL] = response(404, {"message": "Not Found"})
    assert GitHubClient(transport, tmp_path / "x").fetch_history("AoHaneX/Shrimp-it").entries == []


def test_badly_formed_cache_is_ignored(tmp_path, transport):
    client = GitHubClient(transport, tmp_path / "cache")
    path = tmp_path / "cache" / "history" / "AoHaneX__Shrimp-it.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"entries": [{"bogus": 1}], "fetched_at": 1}', encoding="utf-8")
    assert client.cached_history("AoHaneX/Shrimp-it") is None
    assert sort_history([]) == []


# --- uninstall (no Qt) ---------------------------------------------------------------------------------


def portable_copy(root: Path, app_id: str = "shrimpit") -> tuple[Path, Path]:
    folder = root / "Apps" / app_id / "versions" / "1.1.0"
    folder.mkdir(parents=True)
    exe = folder / "ShrimpIt.exe"
    exe.write_bytes(b"MZ")
    (folder / "_internal").mkdir()
    (folder / "_internal" / "lib.dll").write_bytes(b"dll")
    return folder, exe


@pytest.fixture
def shrimpit(catalog):
    return catalog.get("shrimpit")


def make_uninstaller(tmp_path, running=lambda folder: [], **kwargs) -> Uninstaller:
    kwargs.setdefault("remove_entry", lambda app_id: False)  # never the real registry in tests
    return Uninstaller(tmp_path / "Apps", StateStore(tmp_path / "state.json"), NO_SYSTEM, running=running, **kwargs)


def test_portable_uninstall_removes_only_the_app_folder(tmp_path, shrimpit):
    folder, exe = portable_copy(tmp_path)
    neighbour = tmp_path / "Apps" / "manta-layers" / "keep.txt"
    neighbour.parent.mkdir(parents=True)
    neighbour.write_text("x")
    user_data = tmp_path / "LocalAppData" / "BlueShrimp" / "Shrimpit" / "history.json"
    user_data.parent.mkdir(parents=True)
    user_data.write_text("{}")
    uninstaller = make_uninstaller(tmp_path)
    uninstaller.state.set_record("shrimpit", InstallRecord("portable", str(exe), "1.1.0", str(folder)))
    result = uninstaller.uninstall(shrimpit, installation(exe))
    assert not result.leftovers and not (tmp_path / "Apps" / "shrimpit").exists()
    assert neighbour.exists() and user_data.exists()  # other apps and user data are never touched
    assert uninstaller.state.record("shrimpit") is None


def test_uninstall_refuses_unsafe_or_unsupported_cases(tmp_path, shrimpit):
    _folder, exe = portable_copy(tmp_path)
    uninstaller = make_uninstaller(tmp_path)
    with pytest.raises(UninstallUnsupported):
        uninstaller.uninstall(shrimpit, None)  # not installed
    with pytest.raises(UninstallUnsupported):
        uninstaller.uninstall(shrimpit, installation(exe, kind="manual"))
    outside = tmp_path / "Programs" / "ShrimpIt.exe"
    outside.parent.mkdir()
    outside.write_bytes(b"MZ")
    with pytest.raises(Exception, match="rien n'a été supprimé"):
        uninstaller.uninstall(shrimpit, installation(outside))  # record pointing outside Apps/<id>
    assert outside.exists() and exe.exists()


def test_uninstall_refuses_while_running_and_when_locked(tmp_path, shrimpit, monkeypatch):
    _folder, exe = portable_copy(tmp_path)
    running = make_uninstaller(tmp_path, running=lambda path: [exe])
    with pytest.raises(AppRunning):
        running.uninstall(shrimpit, installation(exe))
    uninstaller = make_uninstaller(tmp_path)

    def locked(self, target):
        raise PermissionError("in use")

    monkeypatch.setattr(Path, "replace", locked)
    with pytest.raises(Exception, match="Rien n'a été supprimé"):
        uninstaller.uninstall(shrimpit, installation(exe))
    monkeypatch.undo()
    assert exe.exists()  # nothing deleted


def test_uninstall_refuses_a_link_inside_the_folder(tmp_path, shrimpit):
    folder, exe = portable_copy(tmp_path)
    precious = tmp_path / "Documents"
    precious.mkdir()
    try:
        os.symlink(precious, folder / "link", target_is_directory=True)
    except OSError:
        pytest.skip("creating symbolic links needs Developer Mode or administrator rights on Windows")
    with pytest.raises(Exception, match="lien"):
        make_uninstaller(tmp_path).uninstall(shrimpit, installation(exe))
    assert precious.exists()


def test_leftovers_are_purged_later(tmp_path, shrimpit):
    trash = tmp_path / "Apps" / f"{TRASH_PREFIX}shrimpit-1"
    trash.mkdir(parents=True)
    (trash / "x.dll").write_bytes(b"x")
    assert make_uninstaller(tmp_path).purge_trash() == 1 and not trash.exists()


def test_inno_uninstall_runs_only_the_official_uninstaller(tmp_path, shrimpit):
    folder = tmp_path / "Programs" / "Shrimpit"
    folder.mkdir(parents=True)
    exe = folder / "ShrimpIt.exe"
    exe.write_bytes(b"MZ")
    official = folder / "unins000.exe"
    official.write_bytes(b"MZ")
    calls = []

    def run(command, timeout, check):
        calls.append(command)
        exe.unlink()  # the real uninstaller removes the application
        return type("Done", (), {"returncode": 0})()

    entries = [{"UninstallString": f'"{official}"', "InstallLocation": str(folder)}]
    probes = Probes(uninstall_entries=lambda a, k: entries, file_version=lambda p: None, expand=lambda p: p)
    uninstaller = Uninstaller(
        tmp_path / "Apps",
        StateStore(tmp_path / "s.json"),
        probes,
        running=lambda f: [],
        run_process=run,
        sleep=lambda s: None,
        remove_entry=lambda app_id: removed.append(app_id) or True,  # never the real registry in tests
    )
    removed: list[str] = []
    uninstaller.uninstall(shrimpit, installation(exe, kind="installer"))
    # The entry stayed although the application is gone: only this AppId's orphan entry is removed.
    assert removed == [shrimpit.installer.app_id]
    assert calls == [[str(official), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]]

    rogue = tmp_path / "Elsewhere" / "unins000.exe"
    rogue.parent.mkdir()
    rogue.write_bytes(b"MZ")
    exe.write_bytes(b"MZ")
    entries[0]["UninstallString"] = f'"{rogue}"'  # an uninstaller outside the installation is never run
    with pytest.raises(UninstallUnsupported):
        uninstaller.uninstall(shrimpit, installation(exe, kind="installer"))
    assert len(calls) == 1


# --- through the controller and the real widgets --------------------------------------------------------


@pytest.fixture
def system():
    return FakeSystem()


@pytest.fixture
def mgr(qapp, tmp_path, transport, monkeypatch, system):
    monkeypatch.setattr(controller_module.windows, "get_run_entry", lambda name: None)
    paths = AppPaths(tmp_path / "home")
    paths.ensure()
    transport.routes[MANTA] = response(404, {"message": "Not Found"})
    controller = Controller(paths, Settings(), transport, NO_SYSTEM, process_probe=system.probe())
    controller.installer.running = lambda folder: []
    controller.installer.downloader.sleep = lambda s: None
    yield controller
    controller.shutdown()


@pytest.fixture
def answers(monkeypatch):
    """Scripted dialog answers: ``answers.append(True)`` confirms the next question."""
    queue: list[bool] = []
    asked: list[str] = []

    def confirm(parent, title, text, confirm_label, destructive=True, details=""):
        asked.append(title)
        return queue.pop(0) if queue else False

    monkeypatch.setattr(dialogs, "confirm", confirm)
    monkeypatch.setattr(dialogs, "inform", lambda *args, **kwargs: asked.append("inform"))
    return queue


def install_shrimpit(ctl, transport, version="1.1.0"):
    payload, assets = build_release(version)
    serve_release(transport, payload, assets)
    transport.routes[LATEST] = response(200, payload)
    ctl.check_updates(manual=True)
    wait_until(lambda: not ctl.checking)
    ctl.install("shrimpit")
    wait_until(lambda: "shrimpit" not in ctl._tasks)


def keys(ctl, app_id):
    view = ctl.view(app_id)
    return {
        item.key: item.enabled
        for item in menu_items(view, ctl.running_count(app_id), ctl.has_history(app_id), ctl.uninstall_reason(app_id))
        if item.key != "-"
    }


def test_menus_follow_the_application_state(mgr, transport):
    payload, assets = build_release("1.1.0")
    serve_release(transport, payload, assets)
    transport.routes[LATEST] = response(200, payload)
    mgr.check_updates(manual=True)
    wait_until(lambda: not mgr.checking)
    assert keys(mgr, "shrimpit") == {"open": True, "install": True, "history": True}  # not installed
    assert keys(mgr, "narwhave")["install"] is False  # in development: shown, but disabled

    mgr.install("shrimpit")
    wait_until(lambda: "shrimpit" not in mgr._tasks)
    menu = keys(mgr, "shrimpit")
    assert menu == {"open": True, "launch": True, "update": False, "history": True, "uninstall": True}

    install_shrimpit_newer = build_release("1.2.0")
    serve_release(transport, *install_shrimpit_newer)
    transport.routes[LATEST] = response(200, install_shrimpit_newer[0])
    mgr.check_updates(manual=True)
    wait_until(lambda: not mgr.checking)
    assert keys(mgr, "shrimpit")["update"] is True


def test_home_and_sidebar_open_the_same_menu(mgr):
    from PySide6.QtGui import QIcon

    from reefkit_launcher.ui.main_window import MainWindow

    window = MainWindow(mgr, QIcon())
    opened = []
    window.actions.show_menu = lambda app_id, pos: opened.append(app_id)
    window.library.menu_requested.disconnect()
    window.sidebar.menu_requested.disconnect()
    window.library.menu_requested.connect(window.actions.show_menu)
    window.sidebar.menu_requested.connect(window.actions.show_menu)
    window.library.tiles["shrimpit"].menu_requested.emit("shrimpit", window.pos())
    window.sidebar.app_buttons["shrimpit"].customContextMenuRequested.emit(window.pos())
    assert opened == ["shrimpit", "shrimpit"]
    built = [action.data() for action in window.actions.build_menu("shrimpit").actions() if action.data()]
    assert built == ["open", "install", "history"]
    window._quitting = True
    window.close()


def test_sidebar_order_is_saved_and_survives_a_restart(mgr, transport, system):
    from PySide6.QtGui import QIcon

    from reefkit_launcher.ui.main_window import MainWindow

    window = MainWindow(mgr, QIcon())
    first = list(window.sidebar.order)
    last = first[-1]
    window.sidebar.drop(last, 0)  # drag the last application to the top
    assert window.sidebar.order[0] == last and sorted(window.sidebar.order) == sorted(first)
    window.sidebar.drop(last, 1)  # dropped where it already is: cancelled, nothing saved again
    assert window.sidebar.order[0] == last
    window.sidebar.drop(last, len(first))  # first to last position
    assert window.sidebar.order[-1] == last
    saved = list(mgr.settings.app_order)
    window._quitting = True
    window.close()

    again = Controller(
        mgr.paths, Settings.load(mgr.paths.settings_file), transport, NO_SYSTEM, process_probe=system.probe()
    )
    assert again.app_order() == saved
    again.shutdown()
    mgr.paths.settings_file.write_text('{"app_order": "garbage"}', encoding="utf-8")
    broken = Controller(mgr.paths, Settings.load(mgr.paths.settings_file), transport, NO_SYSTEM)
    assert sorted(broken.app_order()) == sorted(saved)
    broken.shutdown()


def test_close_instances_asks_first_and_never_touches_homonyms(mgr, transport, system, answers):
    install_shrimpit(mgr, transport)
    exe = mgr.view("shrimpit").installation.executable
    for pid in (11, 12, 13):
        system.add(pid, exe, pid)
    system.add(99, Path("C:/Other/ShrimpIt.exe"), 99)  # homonym from another program
    mgr.scan_processes()
    wait_until(lambda: mgr.running_count("shrimpit") == 3)

    from PySide6.QtWidgets import QWidget

    from reefkit_launcher.ui.app_actions import AppActions

    actions = AppActions(mgr, QWidget())
    answers.append(False)  # Cancel
    actions.close_instances("shrimpit")
    assert system.closed_requests == []

    system.refuse.add(12)
    answers.extend([True, False])  # confirm, then decline forcing the refusing one
    actions.close_instances("shrimpit")
    wait_until(lambda: not mgr.closing("shrimpit") and mgr.running_count("shrimpit") == 1)
    assert sorted(system.closed_requests) == [11, 12, 13] and 99 not in system.closed_requests
    assert system.terminated == []

    answers.extend([True, True])  # confirm again, then force the remaining one
    actions.close_instances("shrimpit")
    wait_until(lambda: mgr.running_count("shrimpit") == 0)
    assert system.terminated == [12] and any(row[0] == 99 for row in system.table)


def test_uninstall_through_the_window_keeps_state_in_sync(mgr, transport, system, answers):
    install_shrimpit(mgr, transport)
    from PySide6.QtWidgets import QWidget

    from reefkit_launcher.ui.app_actions import AppActions
    from reefkit_launcher.ui.app_page import AppPage

    page = AppPage(mgr)
    actions = AppActions(mgr, QWidget())
    page.set_actions(actions)
    page.show_app("shrimpit")
    assert page.manage_button.isVisibleTo(page) and page.primary.text() == "Lancer"
    manage = [a.data() for a in actions.build_manage_menu("shrimpit").actions() if a.data()]
    assert manage == ["folder", "shortcut", "github", "portfolio", "mascot", "repair", "uninstall"]

    answers.append(False)  # cancelled: nothing happens
    actions.uninstall("shrimpit")
    assert mgr.view("shrimpit").installed

    exe = mgr.view("shrimpit").installation.executable
    system.add(5, exe, 5)
    mgr.scan_processes()
    wait_until(lambda: mgr.running_count("shrimpit") == 1)
    answers.extend([True, True])  # uninstall, then "close and uninstall"
    actions.uninstall("shrimpit")
    wait_until(lambda: mgr.view("shrimpit").installation is None and "shrimpit" not in mgr._tasks)
    assert system.closed_requests == [5]
    assert not (mgr.paths.apps / "shrimpit").exists()
    page.refresh()
    assert page.primary.text() == "Installer"
    after = [a.data() for a in actions.build_manage_menu("shrimpit").actions() if a.data()]
    assert after == ["github", "portfolio", "mascot"]
    assert keys(mgr, "shrimpit") == {"open": True, "install": True, "history": True}


def test_close_and_uninstall_resumes_after_a_forced_close(mgr, transport, system, answers):
    install_shrimpit(mgr, transport)
    from PySide6.QtWidgets import QWidget

    from reefkit_launcher.ui.app_actions import AppActions

    actions = AppActions(mgr, QWidget())
    exe = mgr.view("shrimpit").installation.executable
    system.add(6, exe, 6)
    system.refuse.add(6)  # "save?" prompt: the normal close request is not enough
    mgr.scan_processes()
    wait_until(lambda: mgr.running_count("shrimpit") == 1)
    answers.extend([True, True, True])  # uninstall, "close and uninstall", then force the close
    actions.uninstall("shrimpit")
    wait_until(lambda: mgr.view("shrimpit").installation is None and "shrimpit" not in mgr._tasks)
    assert system.terminated == [6] and not (mgr.paths.apps / "shrimpit").exists()


def test_declining_the_forced_close_cancels_the_pending_uninstall(mgr, transport, system, answers):
    install_shrimpit(mgr, transport)
    from PySide6.QtWidgets import QWidget

    from reefkit_launcher.ui.app_actions import AppActions

    actions = AppActions(mgr, QWidget())
    exe = mgr.view("shrimpit").installation.executable
    system.add(6, exe, 6)
    system.refuse.add(6)
    mgr.scan_processes()
    wait_until(lambda: mgr.running_count("shrimpit") == 1)
    answers.extend([True, True, False])  # uninstall, "close and uninstall", then do not force
    actions.uninstall("shrimpit")
    wait_until(lambda: not mgr.closing("shrimpit") and len(system.closed_requests) == 1)
    assert "shrimpit" not in actions._uninstall_after_close
    assert mgr.view("shrimpit").installed and system.terminated == []


def test_history_window_selection_and_empty_state(mgr, transport, qapp):
    from reefkit_launcher.core.github import HistoryResult, parse_history
    from reefkit_launcher.ui.history_window import EMPTY, HistoryWindow

    window = HistoryWindow("Shrimp'It")
    entries = parse_history(
        [
            {"tag_name": "v1.9.0", "body": "## Corrections\n- old"},
            {"tag_name": "v1.10.0", "body": "## Nouveautés\n- new"},
            {"tag_name": "v1.8.0", "body": ""},
        ]
    )
    window.set_versions("1.9.0", "1.10.0")
    window.set_result(HistoryResult(entries, False, 1.0))
    assert window.current_version() == "1.10.0" and "Disponible" in window.list.item(0).text()
    assert "Installée" in window.list.item(1).text()
    window.list.setCurrentRow(1)
    assert "old" in window.notes.toPlainText()
    window.list.setCurrentRow(2)
    assert "pas de notes" in window.notes.toPlainText()
    window.set_result(HistoryResult(entries, True, 1.0))  # refresh keeps the selected version
    assert window.current_version() == "1.8.0"
    window.set_result(HistoryResult([], False, None))
    assert window.status.text() == EMPTY

    mgr.load_history("shrimpit")  # no route: offline, nothing cached
    received = []
    mgr.history_loaded.connect(lambda app_id, result: received.append(result))
    mgr.load_history("shrimpit")
    wait_until(lambda: received)
    assert received[0].entries == []
    transport.routes[HISTORY_URL] = response(200, [{"tag_name": "v1.0.0"}])
    received.clear()
    mgr.load_history("shrimpit")
    wait_until(lambda: received)
    assert [e.version for e in received[0].entries] == ["1.0.0"]
    assert [e.version for e in mgr.cached_history("shrimpit").entries] == ["1.0.0"]  # kept for offline use
    assert json.loads((mgr.paths.cache / "history" / "AoHaneX__Shrimp-it.json").read_text(encoding="utf-8"))


# --- sandbox: the PC's installations are shown, never used ------------------------------------------------


def test_isolated_sandbox_reports_the_pc_installation_and_asks_first(qapp, tmp_path, transport, monkeypatch, answers):
    monkeypatch.setattr(controller_module.windows, "get_run_entry", lambda name: None)
    programs = tmp_path / "Programs" / "Shrimpit"
    programs.mkdir(parents=True)
    (programs / "ShrimpIt.exe").write_bytes(b"MZ")
    entry = [{"InstallLocation": str(programs), "DisplayVersion": "1.1.0"}]
    sandbox_probes = Probes(
        uninstall_entries=lambda a, k: entry if "4EA00032" in a else [],
        file_version=lambda p: None,
        expand=lambda p: "Z:/none",
        include_system=False,  # isolated sandbox
    )
    paths = AppPaths(tmp_path / "sandbox")
    paths.ensure()
    transport.routes[MANTA] = response(404, {"message": "Not Found"})
    ctl = Controller(paths, Settings(), transport, sandbox_probes, process_probe=FakeSystem().probe())
    try:
        view = ctl.view("shrimpit")
        # The PC's copy is recognised as installed, but stays read-only for the sandbox.
        assert view.installation is not None and view.installation.version == "1.1.0"
        assert view.outside_sandbox == view.installation and ctl.is_pc_copy("shrimpit")
        assert "bac à sable" in ctl.uninstall_reason("shrimpit")
        assert keys(ctl, "shrimpit")["launch"] is True and keys(ctl, "shrimpit")["uninstall"] is False
        removed = []
        ctl.uninstaller.uninstall = lambda app, inst: removed.append(app.id)
        ctl.uninstall("shrimpit")  # refused even if called directly
        assert removed == [] and (programs / "ShrimpIt.exe").exists()

        from PySide6.QtWidgets import QWidget

        from reefkit_launcher.ui.app_actions import AppActions

        installs = []
        ctl.install = lambda app_id, automatic=False: installs.append(app_id)
        actions = AppActions(ctl, QWidget())
        answers.append(False)  # « Annuler »: no separate copy
        actions.install("shrimpit")
        assert installs == [] and answers == []
        answers.append(True)  # a separate copy inside the sandbox
        actions.install("shrimpit")
        assert installs == ["shrimpit"]
        assert ctl.installer.choose_method(view.app, view.installation) == "portable"  # never the PC's installer
    finally:
        ctl.shutdown()


def test_real_profile_has_no_outside_copy(mgr):
    assert all(view.outside_sandbox is None for view in mgr.views.values())


def test_uninstall_entry_of_the_menu_is_red(mgr, transport):
    install_shrimpit(mgr, transport)
    from PySide6.QtWidgets import QPushButton, QWidget, QWidgetAction

    from reefkit_launcher.ui.app_actions import AppActions

    menu = AppActions(mgr, QWidget()).build_menu("shrimpit")
    danger = [a for a in menu.actions() if a.data() == "uninstall"]
    assert len(danger) == 1 and isinstance(danger[0], QWidgetAction)
    button = danger[0].defaultWidget()
    assert isinstance(button, QPushButton) and button.objectName() == "menuDanger" and button.isEnabled()
    ran = []
    menu.findChild(QWidget)  # the menu owns the button
    danger[0].triggered.disconnect()
    danger[0].triggered.connect(lambda: ran.append("uninstall"))
    button.click()
    assert ran == ["uninstall"]


# --- sidebar groups: installed first, then not installed, each alphabetical -----------------------------


def test_grouped_order_keeps_relative_order():
    from reefkit_launcher.core.library import grouped_order

    assert grouped_order(["a", "b", "c", "d"], {"c", "a"}) == ["a", "c", "b", "d"]
    assert grouped_order(["a", "b"], set()) == ["a", "b"]


def test_installed_apps_move_to_the_top_and_back(mgr, transport):
    def names():
        return [mgr.views[app_id].app.display_name for app_id in mgr.app_order()]

    before = names()
    assert before == sorted(before, key=str.casefold)  # nothing installed: plain alphabetical order
    install_shrimpit(mgr, transport)
    after = names()
    assert after[0] == "Shrimp'It" and after[1:] == sorted(after[1:], key=str.casefold)
    mgr.uninstall("shrimpit")
    wait_until(lambda: mgr.view("shrimpit").installation is None and "shrimpit" not in mgr._tasks)
    assert names() == before


def test_sidebar_greys_not_installed_apps_and_keeps_drops_in_their_group(mgr, transport):
    from PySide6.QtGui import QIcon

    from reefkit_launcher.ui.main_window import MainWindow

    install_shrimpit(mgr, transport)
    window = MainWindow(mgr, QIcon())
    order = window.sidebar.order
    assert order[0] == "shrimpit" and window.sidebar.installed == {"shrimpit"}
    received = []
    window.sidebar.reordered.connect(received.append)
    window.sidebar.drop(order[-1], 0)  # a not-installed app dropped above the installed one
    assert received and received[-1].index(order[-1]) >= 1  # it stays in its own group
    window._quitting = True
    window.close()


# --- « ⋯ » management menu and desktop shortcut ------------------------------------------------------------


def test_manage_menu_only_lists_possible_actions(tmp_path):
    from reefkit_launcher.core.catalog import parse_catalog
    from reefkit_launcher.core.library import AppView, TaskState, manage_items
    from tests.conftest import CATALOG_DATA

    catalog = parse_catalog(CATALOG_DATA)
    exe = tmp_path / "ShrimpIt.exe"
    exe.write_bytes(b"MZ")
    installed = AppView(catalog.get("shrimpit"), installation(exe))

    def keys_of(items):
        return [item.key for item in items]

    # « Thème de la mascotte » is on every application's menu, installed or not, public or not.
    assert keys_of(manage_items(installed)) == ["folder", "shortcut", "github", "mascot", "-", "uninstall"]
    assert keys_of(manage_items(installed, folder_exists=False)) == ["shortcut", "github", "mascot", "-", "uninstall"]
    assert keys_of(manage_items(installed, uninstall_reason="copie du PC")) == [
        "folder",
        "shortcut",
        "github",
        "mascot",
    ]
    assert keys_of(manage_items(installed, has_repository=False)) == ["folder", "shortcut", "mascot", "-", "uninstall"]
    assert keys_of(manage_items(AppView(catalog.get("shrimpit")))) == ["github", "mascot"]  # not installed
    # « Voir la page du projet » comes right after « Voir sur GitHub » and is independent of it and of the install.
    assert keys_of(manage_items(installed, has_portfolio=True)) == [
        "folder", "shortcut", "github", "portfolio", "mascot", "-", "uninstall",
    ]  # fmt: skip
    assert keys_of(manage_items(installed, has_repository=False, has_portfolio=True)) == [
        "folder", "shortcut", "portfolio", "mascot", "-", "uninstall",
    ]  # fmt: skip
    assert keys_of(manage_items(AppView(catalog.get("shrimpit")), has_portfolio=True)) == [
        "github", "portfolio", "mascot",
    ]  # fmt: skip
    assert keys_of(manage_items(AppView(catalog.get("future-app")), has_repository=False, has_portfolio=True)) == [
        "portfolio",
        "mascot",
    ]  # a project without a public repository still gets its page
    only_mascot = manage_items(AppView(catalog.get("future-app")), has_repository=False)
    assert keys_of(only_mascot) == ["mascot"]  # every application has at least its official mascot
    busy = manage_items(installed.with_(task=TaskState("install")))
    assert busy[-1].key == "uninstall" and not busy[-1].enabled
    assert "update" not in keys_of(manage_items(installed))  # « Mettre à jour » stays on the page


def test_menu_stays_inside_the_window():
    from PySide6.QtCore import QRect, QSize

    from reefkit_launcher.ui.app_actions import menu_origin

    window = QRect(100, 100, 800, 600)  # x 100..899, y 100..699
    below = menu_origin(QRect(500, 200, 40, 40), QSize(250, 180), window)
    assert below.x() == 540 - 250 and below.y() == 239 + 4  # right edges aligned, under the button
    near_bottom = menu_origin(QRect(500, 650, 40, 40), QSize(250, 180), window)
    assert near_bottom.y() + 180 <= 650  # opens above the button
    near_left = menu_origin(QRect(105, 200, 40, 40), QSize(250, 180), window)
    assert near_left.x() == 100  # never outside the window


def test_desktop_shortcut_passes_paths_outside_the_command(tmp_path):
    from reefkit_launcher.core.shortcuts import SCRIPT, ShortcutError, create_desktop_shortcut

    exe = tmp_path / "App; Remove-Item C" / "ShrimpIt.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"MZ")
    calls = []

    def run(command, env, **kwargs):
        calls.append((command, env))
        return type("Done", (), {"returncode": 0})()

    link = create_desktop_shortcut("Shrimp'It", exe, folder=tmp_path, run=run)
    command, env = calls[0]
    assert command[-1] == SCRIPT and str(exe) not in " ".join(command)  # never inside the command text
    assert env["REEFKIT_TARGET"] == str(exe) and env["REEFKIT_LINK"] == str(link)
    assert link == tmp_path / "Shrimp'It.lnk" and command[0].lower().endswith("powershell.exe")
    with pytest.raises(ShortcutError):
        create_desktop_shortcut("Shrimp'It", tmp_path / "missing.exe", folder=tmp_path, run=run)


def test_every_status_has_a_chip_tone():
    from reefkit_launcher.core.library import Status
    from reefkit_launcher.ui.widgets import STATUS_TONES

    assert set(STATUS_TONES) == set(Status)  # a missing tone crashed the window during an uninstall


def test_inno_uninstall_waits_for_the_entry_and_keeps_a_live_one(tmp_path, shrimpit):
    folder = tmp_path / "Programs" / "Shrimpit"
    folder.mkdir(parents=True)
    exe = folder / "ShrimpIt.exe"
    exe.write_bytes(b"MZ")
    (folder / "unins000.exe").write_bytes(b"MZ")
    other = tmp_path / "Other"  # a second, still installed copy registered under the same AppId
    other.mkdir()
    (other / "ShrimpIt.exe").write_bytes(b"MZ")
    entries = [{"UninstallString": f'"{folder / "unins000.exe"}"', "InstallLocation": str(folder)}]
    polls = []

    def uninstall_entries(app_id, key):
        polls.append(1)
        return entries

    def run(command, timeout, check):
        assert any(part.startswith("/LOG=") for part in command)  # the uninstaller keeps a log
        exe.unlink()
        entries.append({"InstallLocation": str(other)})
        return type("Done", (), {"returncode": 0})()

    removed: list[str] = []
    probes = Probes(uninstall_entries=uninstall_entries, file_version=lambda p: None, expand=lambda p: p)
    uninstaller = Uninstaller(
        tmp_path / "Apps",
        StateStore(tmp_path / "s.json"),
        probes,
        running=lambda f: [],
        run_process=run,
        sleep=lambda s: None,
        wait=5,
        logs=tmp_path / "Logs",
        remove_entry=lambda a: removed.append(a) or True,
    )
    uninstaller.uninstall(shrimpit, installation(exe, kind="installer"))
    assert len(polls) > 3  # it waited for the entry to disappear
    assert removed == []  # an entry still pointing to an existing copy is never removed


def test_desktop_shortcut_never_overwrites_a_shortcut_to_something_else(tmp_path):
    from reefkit_launcher.core.shortcuts import NAME_TAKEN, create_desktop_shortcut

    exe = tmp_path / "ShrimpIt.exe"
    exe.write_bytes(b"MZ")
    taken = {"Shrimp'It.lnk", "Shrimp'It (2).lnk"}  # same names, other targets
    tried = []

    def run(command, env, **kwargs):
        name = env["REEFKIT_LINK"].rsplit("\\", 1)[-1].rsplit("/", 1)[-1]
        tried.append(name)
        return type("Done", (), {"returncode": NAME_TAKEN if name in taken else 0})()

    link = create_desktop_shortcut("Shrimp'It", exe, folder=tmp_path, run=run)
    assert tried == ["Shrimp'It.lnk", "Shrimp'It (2).lnk", "Shrimp'It (3).lnk"]
    assert link == tmp_path / "Shrimp'It (3).lnk"


def test_names_from_github_are_never_rendered_as_html(qapp):
    from PySide6.QtCore import Qt

    from reefkit_launcher.ui import dialogs
    from reefkit_launcher.ui.widgets import Chip, Label

    label = Label('<img src="https://evil.example/x.png"><b>v1.0</b>')
    assert label.textFormat() == Qt.TextFormat.PlainText
    assert Chip("<b>x</b>").textFormat() == Qt.TextFormat.PlainText
    box = dialogs.message_box(None, "t", "<a href='x'>release</a>", "<b>details</b>")
    assert box.textFormat() == Qt.TextFormat.PlainText


def test_start_menu_prune_removes_only_stale_links_and_the_empty_folder(tmp_path):
    from reefkit_launcher.core.shortcuts import prune_start_menu

    folder = tmp_path / "ReefKit"
    folder.mkdir()
    (folder / "Shrimp'It.lnk").write_bytes(b"")
    (folder / "Old App.lnk").write_bytes(b"")
    prune_start_menu(["Shrimp'It"], folder=folder)
    assert [p.name for p in folder.iterdir()] == ["Shrimp'It.lnk"]
    prune_start_menu([], folder=folder)
    assert not folder.exists()


def test_start_menu_shortcut_is_overwritten_in_place(tmp_path):
    from reefkit_launcher.core.shortcuts import sync_start_menu_shortcut

    exe = tmp_path / "App.exe"
    exe.write_bytes(b"")
    seen = {}

    def run(command, env, **kwargs):
        seen.update(env)
        return type("Done", (), {"returncode": 0})()

    link = sync_start_menu_shortcut("Shrimp'It", exe, folder=tmp_path / "menu", run=run)
    assert link == tmp_path / "menu" / "Shrimp'It.lnk" and seen["REEFKIT_OVERWRITE"] == "1"


def fake_lnk(target: str, unicode_paths: bool = True) -> bytes:
    """A minimal shell link (MS-SHLLINK): header, then a LinkInfo holding the local target path."""
    header = bytearray(0x4C)
    header[:4] = (0x4C).to_bytes(4, "little")
    header[0x14:0x18] = (2).to_bytes(4, "little")  # HasLinkInfo only
    ansi = target.encode("mbcs" if sys.platform == "win32" else "latin-1", "replace") + b"\0" + b"\0"
    wide = target.encode("utf-16-le") + b"\0\0" + b"\0\0"
    size = 0x24 if unicode_paths else 0x1C
    base = size
    after = base + len(ansi)
    info = bytearray(size)
    info[0:4] = (after + len(wide)).to_bytes(4, "little")
    info[4:8] = size.to_bytes(4, "little")
    info[8:12] = (1).to_bytes(4, "little")  # VolumeIDAndLocalBasePath
    info[0x10:0x14] = base.to_bytes(4, "little")
    info[0x18:0x1C] = (base + len(ansi) - 1).to_bytes(4, "little")  # empty suffix = the final NUL
    if unicode_paths:
        info[0x1C:0x20] = after.to_bytes(4, "little")
        info[0x20:0x24] = (after + len(wide) - 2).to_bytes(4, "little")
    return bytes(header + info + ansi + (wide if unicode_paths else b""))


def test_a_correct_shortcut_is_recognised_without_starting_powershell(tmp_path):
    from reefkit_launcher.core.shortcuts import create_desktop_shortcut, link_target

    exe = tmp_path / "Dossier é" / "App.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"")
    menu = tmp_path / "menu"
    menu.mkdir()
    (menu / "Shrimp'It.lnk").write_bytes(fake_lnk(str(exe)))
    assert link_target(menu / "Shrimp'It.lnk") == str(exe)
    calls = []
    run = lambda *a, **k: calls.append(a) or type("Done", (), {"returncode": 0})()  # noqa: E731

    assert create_desktop_shortcut("Shrimp'It", exe, menu, run=run, overwrite=True) == menu / "Shrimp'It.lnk"
    assert calls == []  # already pointing at the executable (same rule as the script's exit 0)

    other = tmp_path / "Other.exe"
    other.write_bytes(b"")
    create_desktop_shortcut("Shrimp'It", other, menu, run=run, overwrite=True)  # re-pointing needs PowerShell
    assert len(calls) == 1


def test_an_unreadable_shortcut_falls_back_to_powershell(tmp_path):
    from reefkit_launcher.core.shortcuts import create_desktop_shortcut, link_target

    exe = tmp_path / "App.exe"
    exe.write_bytes(b"")
    for content in (b"", b"not a link", fake_lnk(str(exe))[:60]):
        (tmp_path / "A.lnk").write_bytes(content)
        assert link_target(tmp_path / "A.lnk") is None
    calls = []
    run = lambda *a, **k: calls.append(a) or type("Done", (), {"returncode": 0})()  # noqa: E731
    create_desktop_shortcut("A", exe, tmp_path, run=run, overwrite=True)
    assert len(calls) == 1


def test_a_truncated_or_oversized_shortcut_is_unreadable_and_never_loops(tmp_path):
    from reefkit_launcher.core.shortcuts import MAX_LINK_SIZE, link_target

    exe = tmp_path / "App.exe"
    good = fake_lnk(str(exe))
    link = tmp_path / "A.lnk"
    for cut in (1, 2, 3, 4, 6):  # the Unicode string loses its terminator: it must end, not spin
        link.write_bytes(good[:-cut])
        assert link_target(link) is None
    link.write_bytes(good + b"\0" * MAX_LINK_SIZE)
    assert link_target(link) is None


@pytest.fixture
def start_menu(monkeypatch):
    """Record what the controller asks of the Start menu instead of running PowerShell."""
    calls = {"sync": [], "prune": []}
    monkeypatch.setattr(
        controller_module.shortcuts, "sync_start_menu_shortcut", lambda name, exe: calls["sync"].append((name, exe))
    )
    monkeypatch.setattr(controller_module.shortcuts, "prune_start_menu", lambda keep: calls["prune"].append(set(keep)))
    return calls


def test_start_menu_follows_install_and_uninstall(mgr, transport, start_menu, answers):
    install_shrimpit(mgr, transport)
    wait_until(lambda: not mgr._start_menu_busy and start_menu["sync"])
    exe = mgr.view("shrimpit").installation.executable
    assert start_menu["sync"][-1] == ("Shrimp'It", exe) and start_menu["prune"][-1] == {"Shrimp'It"}

    answers.append(True)
    from PySide6.QtWidgets import QWidget

    from reefkit_launcher.ui.app_actions import AppActions

    AppActions(mgr, QWidget()).uninstall("shrimpit")
    wait_until(lambda: mgr.view("shrimpit").installation is None and not mgr._start_menu_busy)
    wait_until(lambda: start_menu["prune"][-1] == set())  # the entry is pruned once the app is gone


def test_start_menu_is_left_alone_in_a_test_copy(mgr, transport, start_menu, monkeypatch):
    monkeypatch.setenv("REEFKIT_HOME", str(mgr.paths.home))
    install_shrimpit(mgr, transport)
    mgr.sync_start_menu()
    assert start_menu == {"sync": [], "prune": []}


def test_project_page_entry_follows_the_catalogue_and_opens_its_portfolio_page(mgr, monkeypatch):
    """« Voir la page du projet »: shown from ``portfolioPage`` alone (installed or not, any status, tools too)."""
    from PySide6.QtWidgets import QWidget

    from reefkit_launcher.ui import app_actions
    from reefkit_launcher.ui.app_actions import AppActions

    opened = []
    monkeypatch.setattr(app_actions.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)
    actions = AppActions(mgr, QWidget())
    base = "https://blue-shrimp.rainbowaohane.workers.dev/"

    def labels(app_id):
        return [a.text() for a in actions.build_manage_menu(app_id).actions() if a.data()]

    for app_id, page in {
        "shrimpit": "shrimpit.html",
        "octotap": "octotap.html",  # in development, never installed
        "jellytimer": "jellytimer.html",
        "reefkit-tools": "reefkit-tools.html",  # a tool
        "narwhave": "reefkit.html",  # no dedicated page yet: the general ReefKit one
        "squidlink": "reefkit.html",
    }.items():
        found = labels(app_id)
        assert found.index("Voir la page du projet") == found.index("Voir sur GitHub") + 1, app_id
        opened.clear()
        actions.run("portfolio", app_id)
        assert opened == [base + page], app_id

    # No page in the catalogue (an older catalogue, a new entry): only the mascot entry, and the key does nothing.
    assert [a.data() for a in actions.build_manage_menu("future-app").actions() if a.data()] == ["mascot"]
    opened.clear()
    actions.run("portfolio", "future-app")
    actions.run("portfolio", "unknown-app")
    assert opened == []
