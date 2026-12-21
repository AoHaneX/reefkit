"""GUI-less tools (kind "tool"): library rules, install / update / uninstall, data left alone, assistant commands."""

from __future__ import annotations

import copy
import gc
import json
import os
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from reefkit_launcher.core import library, stable_path, tools
from reefkit_launcher.core.catalog import parse_catalog
from reefkit_launcher.core.detection import Installation, Probes
from reefkit_launcher.core.github import API
from reefkit_launcher.core.library import AppView, Status, manage_items, menu_items, primary_action, secondary_actions
from reefkit_launcher.core.storage import Settings
from reefkit_launcher.paths import AppPaths
from reefkit_launcher.ui import controller as controller_module
from reefkit_launcher.ui.app_page import AppPage
from reefkit_launcher.ui.controller import Controller
from reefkit_launcher.ui.tool_panel import copy_text
from tests.conftest import CATALOG_DATA, make_zip, release_payload, response, serve_release, sha
from tests.test_ui_controller import wait_until

REPO = "AoHaneX/ReefKit-Tools"
LATEST = f"{API}/repos/{REPO}/releases/latest"
TOOL_ID = "reefkit-tools"
EXE = "reefkit-tools.exe"
# A user name with a space and an accent: the realistic worst case for a path inside a command line.
AWKWARD = Path("C:/Users/Zoë Dupont/AppData/Local/ReefKit/Apps/reefkit-tools/versions/0.1.0/reefkit-tools.exe")


def tool_release(version: str, exe: bytes = b"MZ-tool"):
    portable = make_zip({EXE: exe})
    assets = {f"ReefKitTools-v{version}-win64.zip": portable}
    assets["SHA256SUMS.txt"] = "".join(f"{sha(data)}  {name}\n" for name, data in assets.items()).encode()
    return release_payload(REPO, version, assets), assets


def publish(transport, version: str, **kwargs) -> None:
    payload, assets = tool_release(version, **kwargs)
    serve_release(transport, payload, assets)
    transport.routes[LATEST] = response(200, payload)


def available_catalogue() -> dict:
    """The shipped catalogue once the maintainer has flipped the tool to « available » at publication time."""
    data = copy.deepcopy(CATALOG_DATA)
    entry = next(item for item in data["applications"] if item["id"] == TOOL_ID)
    entry.update(status="available", availableVersion="0.1.0")
    return data


@pytest.fixture(autouse=True)
def cleanup_qt_objects(qapp):
    yield
    gc.collect()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    qapp.processEvents()


@pytest.fixture
def tool_catalogue(tmp_path, monkeypatch):
    path = tmp_path / "catalog.available.json"
    path.write_text(json.dumps(available_catalogue(), ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(controller_module, "bundled_catalog", lambda: path)
    return path


@pytest.fixture
def ctl(qapp, tmp_path, transport, tool_catalogue, monkeypatch):
    monkeypatch.setattr(controller_module.windows, "get_run_entry", lambda name: None)
    probes = Probes(uninstall_entries=lambda a, k: [], file_version=lambda p: None, expand=lambda p: "Z:/none")
    paths = AppPaths(tmp_path / "home")
    paths.ensure()
    controller = Controller(paths, Settings(), transport, probes)
    controller.installer.running = lambda folder: []
    controller.installer.downloader.sleep = lambda s: None
    yield controller
    controller.shutdown()
    controller.runner._graveyard.clear()
    controller.deleteLater()
    qapp.processEvents()


def install_tool(ctl, transport, version: str = "0.1.0") -> None:
    publish(transport, version)
    ctl.check_updates(manual=True)
    wait_until(lambda: not ctl.checking)
    ctl.install(TOOL_ID)
    wait_until(lambda: TOOL_ID not in ctl._tasks)


def tool_data(ctl) -> Path:
    """Where ReefKit Tools keeps its configuration (the catalogue's userData): beside ``Apps``, never inside."""
    return ctl.paths.home / "Tools"


# --- the shipped entry ------------------------------------------------------------------------------------


def test_shipped_tool_is_a_downloadable_portable_without_launch_action(qapp, tmp_path, transport):
    paths = AppPaths(tmp_path / "home")
    paths.ensure()
    controller = Controller(
        paths, Settings(), transport, Probes(uninstall_entries=lambda a, k: [], expand=lambda p: "")
    )
    try:
        view = controller.view(TOOL_ID)
        assert view.app.is_tool and view.app.public_downloads
        assert primary_action(view).key != "launch"  # nothing to launch; the release is resolved later
    finally:
        controller.shutdown()


# --- library rules ----------------------------------------------------------------------------------------


@pytest.fixture
def catalogue():
    return parse_catalog(available_catalogue())


def installed_view(app, version="0.1.0", **changes) -> AppView:
    exe = Path("C:/ReefKit/Apps") / app.id / "versions" / version / app.executable_name
    return AppView(app=app, installation=Installation("portable", exe, version, exe.parent, "test"), **changes)


def test_a_tool_never_offers_launch_or_a_shortcut(catalogue):
    tool, app = catalogue.get(TOOL_ID), catalogue.get("shrimpit")
    view = installed_view(tool)
    assert view.status is Status.UP_TO_DATE and primary_action(view).key == "none"
    assert secondary_actions(view) == []
    keys = {item.key for item in menu_items(view, running=2)}
    assert keys == {"open", "update", "history", "uninstall", "-"}  # no launch, no close
    assert "shortcut" not in {item.key for item in manage_items(view)}
    # The same installed state for an ordinary application keeps all of them.
    plain = installed_view(app, "1.3.0")
    assert primary_action(plain).key == "launch"
    assert {"launch", "close"} <= {item.key for item in menu_items(plain, running=2)}


def test_a_tool_is_not_installed_without_a_published_release_and_updates_like_an_app(catalogue):
    tool = catalogue.get(TOOL_ID)
    assert primary_action(AppView(app=tool)).key == "unavailable"  # available, but no release resolved yet
    assert primary_action(installed_view(tool, "0.1.0", resolved=_resolved(tool, "0.2.0"))).key == "update"


def _resolved(tool, version):
    from reefkit_launcher.core.github import parse_release
    from reefkit_launcher.core.resolver import resolve

    payload, _ = tool_release(version)
    return resolve(tool, parse_release(payload, REPO))


# --- install / update / uninstall through the controller -------------------------------------------------------


def test_install_update_uninstall_leave_the_tool_data_alone(ctl, transport):
    data = tool_data(ctl)
    data.mkdir(parents=True)
    (data / "config.json").write_text('{"allowed": ["C:/Images"]}', encoding="utf-8")
    assert not data.resolve().is_relative_to(ctl.paths.apps.resolve())  # outside Apps\ : no step can reach it

    install_tool(ctl, transport, "0.1.0")
    view = ctl.view(TOOL_ID)
    assert view.status is Status.UP_TO_DATE and view.installation.version == "0.1.0"
    exe = view.installation.executable
    assert exe == ctl.paths.versions_dir(TOOL_ID) / "0.1.0" / EXE and exe.read_bytes() == b"MZ-tool"
    assert ctl.state.record(TOOL_ID).executable == str(exe)
    stable = ctl.paths.bin / TOOL_ID / EXE  # the launch point given to assistants, whatever the version
    assert stable.read_bytes() == b"MZ-tool" and ctl.launch_point(view) == stable

    publish(transport, "0.2.0", exe=b"MZ-newer")
    ctl.check_updates(manual=False)
    wait_until(lambda: not ctl.checking)
    assert ctl.view(TOOL_ID).status is Status.UPDATE_AVAILABLE
    ctl.install(TOOL_ID)
    wait_until(lambda: TOOL_ID not in ctl._tasks)
    view = ctl.view(TOOL_ID)
    assert view.installation.version == "0.2.0" and view.installation.executable.read_bytes() == b"MZ-newer"
    assert exe.is_file()  # the previous version stays, so the old path keeps working for one version
    assert stable.read_bytes() == b"MZ-newer"  # the same path now leads to the new version
    assert ctl.launch_point(view) == stable
    assert (data / "config.json").read_text(encoding="utf-8") == '{"allowed": ["C:/Images"]}'

    ctl.uninstall(TOOL_ID)
    wait_until(lambda: ctl.view(TOOL_ID).installation is None and TOOL_ID not in ctl._tasks)
    assert not ctl.paths.app_dir(TOOL_ID).exists() and not os.path.lexists(ctl.paths.bin / TOOL_ID)
    assert (data / "config.json").read_text(encoding="utf-8") == '{"allowed": ["C:/Images"]}'


def test_a_tool_is_never_launched_nor_given_a_shortcut_nor_a_start_menu_entry(ctl, transport, monkeypatch):
    launched, links, menu = [], [], {"sync": [], "prune": []}
    monkeypatch.setattr(controller_module, "launch", lambda exe: launched.append(exe))
    monkeypatch.setattr(controller_module.shortcuts, "create_desktop_shortcut", lambda *a, **k: links.append(a))
    monkeypatch.setattr(controller_module.shortcuts, "sync_start_menu_shortcut", lambda n, e: menu["sync"].append(n))
    monkeypatch.setattr(controller_module.shortcuts, "prune_start_menu", lambda keep: menu["prune"].append(set(keep)))
    install_tool(ctl, transport)

    ctl.launch(TOOL_ID)
    ctl.create_shortcut(TOOL_ID)
    ctl.sync_start_menu()
    wait_until(lambda: not ctl._start_menu_busy and menu["prune"])
    assert launched == [] and links == [] and menu["sync"] == []
    assert menu["prune"][-1] == set()  # the tool is not among the entries the Start menu keeps


def test_a_tool_update_is_installed_automatically_even_while_its_server_runs(ctl, transport):
    install_tool(ctl, transport, "0.1.0")
    stable = ctl.paths.bin / TOOL_ID / EXE
    ctl.settings.install_updates_automatically = True
    ctl.installer.running = lambda folder: [folder / EXE]  # an assistant keeps the old server open
    publish(transport, "0.2.0", exe=b"MZ-newer")
    ctl.check_updates(manual=False)
    wait_until(lambda: not ctl.checking)
    wait_until(lambda: TOOL_ID not in ctl._tasks and ctl.view(TOOL_ID).installation.version == "0.2.0")
    assert stable.read_bytes() == b"MZ-newer"
    ctl.rollback(TOOL_ID)
    wait_until(lambda: TOOL_ID not in ctl._tasks and ctl.view(TOOL_ID).installation.version == "0.1.0")
    assert stable.read_bytes() == b"MZ-tool"


def test_the_stable_path_is_healed_at_start_and_never_replaces_a_real_folder(ctl, transport):
    install_tool(ctl, transport, "0.1.0")
    link = ctl.paths.bin / TOOL_ID
    stable_path.remove(ctl.paths.bin, TOOL_ID)
    assert not link.exists()
    ctl.heal_stable_paths()
    assert (link / EXE).read_bytes() == b"MZ-tool"
    stable_path.remove(ctl.paths.bin, TOOL_ID)
    link.mkdir()
    (link / "mine.txt").write_text("keep", encoding="utf-8")
    assert stable_path.point(ctl.paths.bin, TOOL_ID, ctl.view(TOOL_ID).installation.directory) is False
    stable_path.remove(ctl.paths.bin, TOOL_ID)  # not a junction: left alone
    assert (link / "mine.txt").read_text(encoding="utf-8") == "keep"
    assert ctl.launch_point(ctl.view(TOOL_ID)) == ctl.view(TOOL_ID).installation.executable  # falls back


# --- commands for AI assistants ----------------------------------------------------------------------------------


def test_command_strings_quote_the_path_and_keep_non_ascii():
    quoted = f'"{AWKWARD}"'
    assert tools.mcp_command(AWKWARD) == f"{quoted} mcp"
    assert (
        tools.claude_code_command(AWKWARD) == f"claude mcp add --transport stdio --scope user reefkit -- {quoted} mcp"
    )
    assert tools.codex_command(AWKWARD) == f"codex mcp add reefkit -- {quoted} mcp"
    snippet = tools.json_snippet(AWKWARD)
    assert "\\\\Zoë Dupont\\\\" in snippet  # backslashes doubled, the accent not turned into \u00eb
    assert json.loads("{" + snippet + "}") == {"reefkit": {"command": str(AWKWARD), "args": ["mcp"]}}
    assert [c.key for c in tools.connections(AWKWARD)] == ["mcp", "claude-code", "codex", "json"]


def test_a_path_with_a_double_quote_is_refused():
    with pytest.raises(ValueError):
        tools.mcp_command(Path('C:/odd"name/reefkit-tools.exe'))


def test_compatible_apps_come_from_the_catalogue_and_the_detection(catalogue):
    tool = catalogue.get(TOOL_ID)
    views = {
        "shrimpit": installed_view(catalogue.get("shrimpit"), "1.3.0"),
        "coralpick": AppView(catalogue.get("coralpick")),
    }
    found = {item.app_id: item for item in tools.compatible_apps(tool, views)}
    assert list(found) == ["shrimpit", "claminder", "octotap"]
    assert found["shrimpit"].presence is tools.Presence.INSTALLED and found["shrimpit"].version == "1.3.0"
    assert found["shrimpit"].name == "Shrimp'It"
    assert found["claminder"].presence is tools.Presence.NOT_IN_CATALOGUE
    views["shrimpit"] = AppView(catalogue.get("shrimpit"))
    assert tools.compatible_apps(tool, views)[0].presence is tools.Presence.NOT_INSTALLED


def test_copy_text_uses_the_system_clipboard(qapp):
    copy_text("claude mcp add reefkit")
    assert QApplication.clipboard().text() == "claude mcp add reefkit"


# --- the page ------------------------------------------------------------------------------------------------------


def test_the_tool_page_shows_commands_only_once_installed(ctl, transport):
    page = AppPage(ctl)
    page.show_app(TOOL_ID)
    assert not page.kind_chip.isHidden() and not page.tool_panel.isHidden()
    assert page.kind_chip.text() == "Outil sans interface"
    assert page.tool_panel.rows == [] and page.secondary.isHidden()
    assert page.primary.text() == "Indisponible" and not page.primary.isEnabled()  # no release known yet

    install_tool(ctl, transport)
    page.refresh()
    exe = ctl.launch_point(ctl.view(TOOL_ID))
    assert exe == ctl.paths.bin / TOOL_ID / EXE
    rows = page.tool_panel.rows
    assert [row.field.text() for row in rows] == [c.text for c in tools.connections(exe)]
    assert page.primary.isHidden() and page.close_button.isHidden()  # no « Lancer », no « × »
    texts = [label.text() for label in page.tool_panel.findChildren(type(page.name))]
    assert "Shrimp'It : non installée" in texts and "claminder : pas encore dans la bibliothèque" in texts
    for row in rows:
        row.button.click()
        assert QApplication.clipboard().text() == row.field.text()
    assert rows[0].button.text() == "Copié"


def test_an_ordinary_app_page_has_no_tool_section(ctl):
    page = AppPage(ctl)
    page.show_app("shrimpit")
    assert page.tool_panel.isHidden() and page.kind_chip.isHidden()


def test_tool_library_entry_is_part_of_the_filters(catalogue):
    view = AppView(catalogue.get(TOOL_ID))
    assert library.matches(view, "reefkit tools") and library.apply_filter([view], library.Filter.NOT_INSTALLED) == [
        view
    ]
