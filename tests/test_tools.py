"""GUI-less tools (kind "tool"): library rules, install / update / uninstall, data left alone, assistant texts,
the ReefKit Tools command line and its own page."""

from __future__ import annotations

import copy
import gc
import json
import os
import re
import subprocess
import tomllib
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QCheckBox, QFileDialog, QFrame, QPushButton

from reefkit_launcher.core import stable_path, tools, tools_cli, windows
from reefkit_launcher.core.assistants import ASSISTANTS
from reefkit_launcher.core.catalog import parse_catalog
from reefkit_launcher.core.detection import Installation, Probes
from reefkit_launcher.core.github import API
from reefkit_launcher.core.library import AppView, Status, manage_items, menu_items, primary_action, secondary_actions
from reefkit_launcher.core.storage import Settings
from reefkit_launcher.paths import AppPaths
from reefkit_launcher.ui import controller as controller_module
from reefkit_launcher.ui import dialogs
from reefkit_launcher.ui.app_page import AppPage
from reefkit_launcher.ui.controller import Controller
from reefkit_launcher.ui.main_window import MainWindow
from reefkit_launcher.ui.navigation import Route
from reefkit_launcher.ui.tool_panel import copy_text
from reefkit_launcher.ui.tools_page import ToolsPage
from reefkit_launcher.ui.widgets import default_logo
from tests.conftest import CATALOG_DATA, SHIPPED_CATALOG_DATA, make_zip, release_payload, response, serve_release, sha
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
    # An unrouted repository is a network failure, which stops the check: give the other ones an answer.
    for other in ("AoHaneX/Shrimp-it", "AoHaneX/manta-layers", "AoHaneX/coralpick"):
        transport.routes.setdefault(f"{API}/repos/{other}/releases/latest", response(404, {"message": "Not Found"}))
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
    # Its « ⋯ » menu carries what its page has no button for.
    expected = ["check", "history", "-", "folder", "github", "mascot", "-", "uninstall"]
    assert [item.key for item in manage_items(view)] == expected
    assert [item.key for item in manage_items(AppView(tool))] == ["check", "history", "-", "github", "mascot"]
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
    assert list(found) == ["shrimpit", "octotap", "coralpick", "manta-layers", "jellytimer"]
    assert found["shrimpit"].presence is tools.Presence.INSTALLED and found["shrimpit"].version == "1.3.0"
    assert found["shrimpit"].name == "Shrimp'It"
    assert found["octotap"].presence is tools.Presence.NOT_IN_CATALOGUE
    views["shrimpit"] = AppView(catalogue.get("shrimpit"))
    assert tools.compatible_apps(tool, views)[0].presence is tools.Presence.NOT_INSTALLED


def test_copy_text_uses_the_system_clipboard(qapp):
    copy_text("claude mcp add reefkit")
    assert QApplication.clipboard().text() == "claude mcp add reefkit"


# --- the prompt and the manual setup -------------------------------------------------------------------------


@pytest.mark.parametrize("client", [*dict(tools.CLIENTS), tools.DETECT])
def test_the_prompt_carries_the_path_and_the_safety_rules(client):
    prompt = tools.connection_prompt(client, AWKWARD, "0.1.0")
    assert str(AWKWARD) in prompt or json.dumps(str(AWKWARD), ensure_ascii=False) in prompt
    for needed in (
        "reefkit",
        "mcp",
        f'"{AWKWARD}" --version',
        "0.1.0",
        ".avant-reefkit",
        "conserve tous les autres serveurs",
        "doublons",
        "doctor",
        "reefkit_status",
        "redémarr",
        "N'autorise l'accès à aucun dossier",
    ):
        assert needed in prompt, needed
    assert "add-dir" not in prompt and "approval" not in prompt  # nothing grants an access on its own


def test_the_detect_prompt_names_every_client_and_asks_before_writing():
    prompt = tools.connection_prompt(tools.DETECT, AWKWARD)
    assert all(name in prompt for name in ("Claude Code", "Claude Desktop", "Codex", "Google Antigravity"))
    assert "demande-moi lesquels" in prompt


def test_manual_steps_give_valid_configurations():
    codex = [step.text for step in tools.manual_steps("codex", AWKWARD) if step.text]
    assert codex[0] == str(AWKWARD) and tools.codex_command(AWKWARD) in codex
    table = tomllib.loads(tools.toml_config(AWKWARD))
    assert table["mcp_servers"]["reefkit"] == {"command": str(AWKWARD), "args": ["mcp"]}
    for client in ("claude-desktop", "antigravity", "other"):
        assert tools.json_config(AWKWARD) in [step.text for step in tools.manual_steps(client, AWKWARD)]
    assert json.loads(tools.json_config(AWKWARD))["mcpServers"]["reefkit"]["command"] == str(AWKWARD)
    assert tools.claude_code_command(AWKWARD) in [s.text for s in tools.manual_steps("claude-code", AWKWARD)]


# --- the command line of the installed tool ----------------------------------------------------------------


ROWS = [
    {"id": "shrimpit", "name": "Shrimp'It", "state": "available", "read_only": False, "tools": ["a", "b"]},
    {"id": "claminder", "name": "Claminder", "state": "not_installed", "read_only": True, "tools": []},
    {"id": "--help", "name": "injected", "state": "available"},
]


class FakeTool:
    """Stands for ``subprocess.run`` on reefkit-tools.exe."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.options: dict = {}
        self.dirs = ["C:\\Images avec espaces"]
        self.fail: str | None = None

    def __call__(self, command, **options):
        args = command[1:]
        self.calls.append(args)
        self.options = options
        if args == ["--version"]:
            return subprocess.CompletedProcess(command, 0, "reefkit-tools 0.1.0\n", "")
        if args == ["mcp"]:
            answer = json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"tools": [{}, {}, {}]}})
            return subprocess.CompletedProcess(command, 0, '{"id": 1}\n' + answer + "\n", "")
        if self.fail and args[0] == self.fail:
            return subprocess.CompletedProcess(command, 7, '{"error": {"message": "refusé"}}', "")
        if args[:2] == ["connectors", "list"]:
            payload: object = ROWS
        elif args[:2] == ["config", "show"]:
            payload = {"path": "C:/c.json", "connectors": {"shrimpit": {"allowed_dirs": self.dirs}}}
        else:
            payload = {}
        return subprocess.CompletedProcess(command, 0, json.dumps(payload), "")


def test_the_cli_is_read_without_a_shell_and_with_a_timeout(tmp_path):
    fake = FakeTool()
    cli = tools_cli.ToolsCli(AWKWARD, home=tmp_path, run=fake)
    snapshot = cli.snapshot()
    assert [c.id for c in snapshot.connectors] == ["shrimpit", "claminder"]  # an option-like id is dropped
    assert snapshot.connectors[0].features == 2 and snapshot.connectors[1].features == 0
    assert snapshot.connectors[1].state_label == "Non installé"
    assert snapshot.allowed_dirs == ("C:\\Images avec espaces",)
    assert "shell" not in fake.options and fake.options["timeout"] == tools_cli.TIMEOUT_S
    assert fake.options["env"]["REEFKIT_TOOLS_HOME"] == str(tmp_path)  # a sandbox keeps its own configuration
    assert cli.version() == "0.1.0" and cli.mcp_tool_count() == 3
    folder = str(tmp_path / "Mes images & é")
    cli.add_dir(folder)
    assert fake.calls[-1] == ["config", "add-dir", folder, "--json"]
    cli.set_read_only("claminder", False)
    assert fake.calls[-1] == ["connectors", "read-only", "claminder", "off", "--json"]
    drive = Path(tmp_path.anchor)
    cli.remove_dir(str(drive))  # a whole drive authorised elsewhere can still be revoked
    assert fake.calls[-1] == ["config", "remove-dir", str(drive), "--json"]
    for bad in (
        lambda: cli.add_dir("--help"),
        lambda: cli.add_dir(str(drive)),
        lambda: cli.set_enabled("--help", True),
    ):
        with pytest.raises(tools_cli.ToolsCliError):
            bad()


def test_cli_failures_become_readable_errors():
    fake = FakeTool()
    fake.fail = "connectors"
    with pytest.raises(tools_cli.ToolsCliError, match="refusé"):
        tools_cli.ToolsCli(AWKWARD, run=fake).snapshot()

    def slow(command, **options):
        raise subprocess.TimeoutExpired(command, options["timeout"])

    def absent(command, **options):
        raise FileNotFoundError(command[0])

    def garbage(command, **options):
        return subprocess.CompletedProcess(command, 1, "boom", "")

    for run in (slow, absent, garbage):
        with pytest.raises(tools_cli.ToolsCliError):
            tools_cli.ToolsCli(AWKWARD, run=run).snapshot()
        with pytest.raises(tools_cli.ToolsCliError):
            tools_cli.ToolsCli(AWKWARD, run=run).mcp_tool_count()


def test_the_diagnosis_never_claims_an_assistant_is_connected(tmp_path):
    exe = tmp_path / EXE
    exe.write_bytes(b"MZ")
    checks = tools_cli.diagnose(tools_cli.ToolsCli(exe, run=FakeTool()), "0.1.0")
    assert [c.ok for c in checks] == [True, True, True, True, True, None]
    assert "3 outil" in checks[3].detail and checks[4].detail == "1 sur 2"
    missing = tools_cli.diagnose(tools_cli.ToolsCli(tmp_path / "gone.exe", run=FakeTool()), "0.1.0")
    assert missing[-1].ok is False


# --- navigation: an entry of its own, never an application of the library -------------------------------------


def test_reefkit_tools_has_its_own_entry_under_home_and_no_tile(ctl, transport):
    window = MainWindow(ctl, QIcon())
    try:
        side = window.sidebar
        order = [side.layout().itemAt(i).widget() for i in range(side.layout().count())]
        assert order.index(side.tools) == order.index(side.home) + 1
        assert order[order.index(side.tools) + 1] is not side.apps_scroll  # the separator stays between them
        assert not side.tools.isHidden() and side.tools.toolTip() == "ReefKit Tools"  # even when not installed
        assert (side.tools.size(), side.tools.iconSize()) == (side.home.size(), side.home.iconSize())
        assert TOOL_ID not in side.app_buttons and TOOL_ID not in side.order
        assert TOOL_ID not in window.library.tiles and TOOL_ID not in ctl.app_order()
        ctl.set_app_order([TOOL_ID, "shrimpit"])
        assert TOOL_ID not in ctl.app_order()

        side.tools.click()
        assert window.stack.currentWidget() is window.tools_page and side.tools.isChecked()
        window.go(Route.library())
        window.go(Route.app(TOOL_ID))  # an old link to the application page
        assert window.history.current == Route.tools() and window.stack.currentWidget() is window.tools_page
        window.back()
        assert window.stack.currentWidget() is window.library

        publish(transport, "0.1.0")
        ctl.check_updates(manual=True)
        wait_until(lambda: not ctl.checking)
        ctl.install(TOOL_ID)
        wait_until(lambda: TOOL_ID not in ctl._tasks)
        publish(transport, "0.2.0", exe=b"MZ-newer")
        ctl.check_updates(manual=False)
        wait_until(lambda: not ctl.checking)
        assert "0.2.0" in side.tools.toolTip()  # the update is signalled on the entry
    finally:
        window._quitting = True
        window.tray.hide()
        window.hide()
        window.deleteLater()


# --- the page ------------------------------------------------------------------------------------------------------


def buttons(page, text: str) -> list[QPushButton]:
    return [b for b in page.findChildren(QPushButton) if b.text() == text and not b.isHidden()]


def labels(page) -> list[str]:
    return [label.text() for label in page.findChildren(type(page.version))]


@pytest.fixture
def page(ctl):
    fake = FakeTool()
    page = ToolsPage(ctl)
    page.fake = fake
    page.cli_factory = lambda executable, home=None: tools_cli.ToolsCli(executable, home=home, run=fake)
    yield page
    wait_until(lambda: not page.busy)
    page.deleteLater()


def settle(page) -> None:
    wait_until(lambda: not page.busy and not page.assistants.busy)


def test_before_installation_nothing_can_be_copied_and_nothing_is_run(page):
    page.show_page()
    settle(page)
    assert page.primary.text() == "Rechercher la version à installer" and not page.manage_button.isHidden()
    assert page.assistants.prompt("codex") == "" and not page.check.isEnabled()
    assert not page.assistants.connect_several.isEnabled() and not buttons(page, "Connecter")
    assert "Shrimp'It : non installée" in labels(page)
    assert page.fake.calls == []
    assert not buttons(page, "Lancer") and not buttons(page, "×")


def test_each_assistant_keeps_its_prompt_and_manual_setup(ctl, transport, page):
    install_tool(ctl, transport)
    page.show_page()
    settle(page)
    panel = page.assistants
    exe = ctl.launch_point(ctl.view(TOOL_ID))
    assert exe == ctl.paths.bin / TOOL_ID / EXE and panel.path_warning.isHidden()
    entries = dict(filter(None, panel.menu_entries("codex")))
    assert "Déconnecter" not in entries and "Restaurer une sauvegarde" not in entries
    entries["Copier le prompt de connexion"]()
    assert QApplication.clipboard().text() == tools.connection_prompt("codex", exe, "0.1.0")
    assert not panel.copied.isHidden()
    entries["Configuration manuelle"]()
    rows = [row for row in panel.help.command_rows() if row.text == tools.codex_command(exe)]
    assert rows
    rows[0].button.click()
    assert QApplication.clipboard().text() == tools.codex_command(exe) and rows[0].button.text() == "Copié"
    panel.open_group()
    panel.dialog.prompt_link.click()
    assert not panel.dialog.copied.isHidden()
    panel.dialog.reject()
    assert QApplication.clipboard().text() == tools.connection_prompt(tools.DETECT, exe, "0.1.0")


def test_an_assistant_is_connected_only_after_a_confirmation(ctl, transport, page, monkeypatch):
    install_tool(ctl, transport)
    panel = page.assistants
    config = panel.env.home / ".codex" / "config.toml"
    config.parent.mkdir(parents=True)
    page.show_page()
    settle(page)
    assert "Non détecté" in labels(page) and "Disponible" in labels(page)

    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: False)
    buttons(page, "Connecter")[0].click()
    settle(page)
    assert not config.exists()

    asked = []
    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: asked.append(k.get("details", "")) or True)
    buttons(page, "Connecter")[0].click()
    settle(page)
    exe = ctl.launch_point(ctl.view(TOOL_ID))
    assert tomllib.loads(config.read_text(encoding="utf-8"))["mcp_servers"]["reefkit"]["command"] == str(exe)
    assert str(config) in asked[0] and "Permissions actuelles" in asked[0]
    assert "Redémarrage nécessaire" in labels(page)
    assert panel.help.isVisible()  # the connection opens the result, with the sentence to send
    assert panel.help.sentence.toPlainText() == tools.CHECK_SENTENCE
    panel.help.accept()

    buttons(page, "Vérifier la connexion")[0].click()
    settle(page)
    assert panel.help.isVisible() and panel.help.heading.text() == "Tout est prêt pour Codex"
    buttons(panel.help, "Copier la phrase")[0].click()
    assert QApplication.clipboard().text() == tools.CHECK_SENTENCE
    panel.help.accept()

    [leave] = buttons(page, "Déconnecter")
    assert leave.objectName() == "danger"
    leave.click()
    settle(page)
    assert "reefkit" not in config.read_text(encoding="utf-8") and not buttons(page, "Déconnecter")
    dict(filter(None, panel.menu_entries("codex")))["Restaurer une sauvegarde"]()
    settle(page)
    assert "[mcp_servers.reefkit]" in config.read_text(encoding="utf-8")


def test_the_first_installation_offers_to_connect_several_and_nothing_is_ticked(ctl, transport):
    window = MainWindow(ctl, QIcon())
    page = window.tools_page
    page.cli_factory = lambda executable, home=None: tools_cli.ToolsCli(executable, home=home, run=FakeTool())
    home = page.assistants.env.home
    try:
        (home / ".codex").mkdir(parents=True)
        (home / ".grok").mkdir()
        (home / ".grok" / "config.toml").write_text("broken = [", encoding="utf-8")
        window.show()
        window.go(Route.tools())
        install_tool(ctl, transport)
        wait_until(lambda: page.assistants.dialog is not None)
        settle(page)
        dialog = page.assistants.dialog
        assert ctl.settings.assistants_offered and set(dialog.boxes) == {"codex", "grok"}
        assert not dialog.selected()

        dialog.select_all.click()
        dialog.connect_button.click()
        wait_until(lambda: dialog.later.text() == "Fermer")
        settle(page)
        assert dialog.failed == ["grok"] and not dialog.retry.isHidden()
        assert "Configuré" in dialog.results["codex"].text() and "Échec" in dialog.results["grok"].text()
        assert "reefkit" in (home / ".codex" / "config.toml").read_text(encoding="utf-8")
        assert (home / ".grok" / "config.toml").read_text(encoding="utf-8") == "broken = ["
        dialog.reject()
    finally:
        window._quitting = True
        window.tray.hide()
        window.hide()
        window.deleteLater()


def test_an_installation_suggests_the_tool_once_and_remembers_the_answer(ctl):
    window = MainWindow(ctl, QIcon())
    try:
        bar = window.suggestion
        ctl.first_install.emit("shrimpit", True)  # an automatic task says nothing
        assert bar.isHidden()
        ctl.first_install.emit("shrimpit", False)
        assert not bar.isHidden() and "Shrimp'It" in bar.heading.text() and bar.accept_button.text() == "Découvrir"
        buttons(window, "Plus tard")[0].click()
        assert bar.isHidden() and ctl.settings.tool_suggestion_after > "2026"
        window._suggested = False  # a later session
        ctl.first_install.emit("shrimpit", False)
        assert bar.isHidden()

        ctl.settings_path_check = Settings.load(ctl.paths.settings_file)
        assert ctl.settings_path_check.tool_suggestion_after == ctl.settings.tool_suggestion_after
        window.go(Route.settings())
        window.settings_page.suggestions.setChecked(False)
        window.settings_page.suggestions.setChecked(True)
        assert ctl.settings.tool_suggestion_after == ""
        ctl.first_install.emit("shrimpit", False)
        buttons(window, "Découvrir")[0].click()
        assert window.stack.currentWidget() is window.tools_page
        window._suggested = False
        ctl.first_install.emit("coralpick", False)
        buttons(window, "Ne plus afficher")[0].click()
        assert not ctl.settings.tool_suggestions
    finally:
        window._quitting = True
        window.tray.hide()
        window.hide()
        window.deleteLater()


def test_a_compatible_application_says_so_on_demand(ctl):
    page = AppPage(ctl)
    page.show_app("shrimpit")
    assert not page.assistant_link.isHidden() and page.assistant_info.isHidden()
    page.assistant_link.click()
    assert not page.assistant_info.isHidden() and "dossiers" in page.assistant_text.text()
    opened = []
    page.open_tools.connect(opened.append)
    page.assistant_open.click()
    assert opened == ["shrimpit"]
    page.show_app("narwhave")
    assert page.assistant_link.isHidden() and page.assistant_info.isHidden()
    page.deleteLater()


def test_connectors_are_asked_once_then_only_after_a_change(ctl, transport, page, monkeypatch):
    install_tool(ctl, transport)
    page.show_page()
    wait_until(lambda: not page.busy)
    calls = len(page.fake.calls)
    page.show_page()
    assert len(page.fake.calls) == calls  # opening the page again asks nothing
    assert "Shrimp'It" in labels(page) and "Non installé" in labels(page)

    buttons(page, "Désactiver")[0].click()
    wait_until(lambda: not page.busy)
    assert ["connectors", "disable", "shrimpit", "--json"] in page.fake.calls

    # Granting writes asks first; refusing changes nothing.
    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: False)

    def writing():
        boxes = [b for b in page.findChildren(QCheckBox) if b.text().startswith("Autoriser") and not b.isHidden()]
        assert len(boxes) == 1  # one switch for every application
        return boxes[0]

    assert not writing().isChecked()
    assert "Pour l'instant, les modifications sont autorisées seulement pour : Shrimp'It." in labels(page)
    writing().click()
    wait_until(lambda: not page.busy)
    assert not writing().isChecked()
    assert not any(call[:2] == ["connectors", "read-only"] for call in page.fake.calls)
    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: True)
    writing().click()
    wait_until(lambda: not page.busy)
    for connector in ("shrimpit", "claminder"):
        assert ["connectors", "read-only", connector, "off", "--json"] in page.fake.calls

    assert not buttons(page, "Retirer")  # the folders are folded away until asked
    buttons(page, "1 dossier(s) autorisé(s)")[0].click()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(ctl.paths.home))
    buttons(page, "Ajouter un dossier…")[0].click()
    wait_until(lambda: not page.busy)
    assert ["config", "add-dir", str(ctl.paths.home), "--json"] in page.fake.calls
    buttons(page, "Retirer")[0].click()
    wait_until(lambda: not page.busy)
    assert ["config", "remove-dir", page.fake.dirs[0], "--json"] in page.fake.calls

    page.fake.fail = "connectors"
    page.refresh_connectors.click()
    wait_until(lambda: not page.busy)
    assert page.connectors_status.text() == "ReefKit Tools : refusé"

    page.fake.fail = None
    page.check.click()
    wait_until(lambda: any("Serveur MCP opérationnel" in text for text in labels(page)))

    ctl.uninstall(TOOL_ID)
    wait_until(lambda: ctl.view(TOOL_ID).installation is None and TOOL_ID not in ctl._tasks)
    page.refresh()
    settle(page)
    assert page.snapshot is None and page.assistants.prompt("codex") == ""


def test_an_ordinary_app_page_has_no_tool_chip(ctl):
    page = AppPage(ctl)
    page.show_app("shrimpit")
    assert page.kind_chip.isHidden()


def test_the_groups_fold_away_and_stay_folded(ctl, transport, page):
    install_tool(ctl, transport)
    panel = page.assistants
    (panel.env.home / ".codex").mkdir(parents=True)
    page.refresh()
    panel.detect()
    settle(page)

    def heading(start):
        return next(b for b in panel.findChildren(QPushButton, "group") if b.text().startswith(start))

    def card(key):
        return next(f for f in panel.findChildren(QFrame) if f.property("assistant") == key)

    assert heading("Installés").text() == "Installés sur ce PC (1)"
    assert not card("codex").isHidden() and card("codex").parent() is not card("grok").parent()
    heading("Non installés").click()
    assert card("grok").parent().isHidden() and not card("codex").parent().isHidden()
    assert ctl.settings.assistant_groups_closed == ["others"]
    panel.refresh()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    assert card("grok").parent().isHidden()
    heading("Non installés").click()
    assert not card("grok").parent().isHidden() and ctl.settings.assistant_groups_closed == []


def test_every_assistant_has_its_own_default_image(qapp):
    keys = [*(item.key for item in ASSISTANTS), "other"]
    images = [default_logo(key, 36).toImage() for key in keys]
    assert all(image != default_logo("", 36).toImage() for image in images)  # something is drawn
    assert all(images.count(image) == 1 for image in images)


def test_the_installer_box_installs_the_tool_once(ctl, transport):
    ctl.settings.requested_installs = [TOOL_ID]
    ctl.check_updates(manual=False)  # nothing published yet: the request waits
    wait_until(lambda: not ctl.checking)
    assert ctl.settings.requested_installs == [TOOL_ID] and ctl.view(TOOL_ID).installation is None
    publish(transport, "0.1.0")
    ctl.check_updates(manual=False)
    wait_until(lambda: ctl.view(TOOL_ID).installation is not None and ctl.view(TOOL_ID).task is None)
    assert not ctl.settings.requested_installs
    ctl.uninstall(TOOL_ID)
    wait_until(lambda: ctl.view(TOOL_ID).installation is None and ctl.view(TOOL_ID).task is None)
    ctl.check_updates(manual=False)
    wait_until(lambda: not ctl.checking)
    assert ctl.view(TOOL_ID).installation is None and ctl.view(TOOL_ID).task is None


def test_the_stable_path_is_still_read_when_windows_refuses_to_follow_it(ctl, transport, monkeypatch):
    """Started by an installer, the launcher may read a junction but not traverse it (WinError 448)."""
    install_tool(ctl, transport, "0.1.0")
    real = os.path.realpath

    def guarded(path, *args, **kwargs):
        if str(ctl.paths.bin) in str(path):
            raise OSError(22, "untrusted mount point")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os.path, "realpath", guarded)
    ctl.heal_stable_paths()
    assert ctl.launch_point(ctl.view(TOOL_ID)) == ctl.paths.bin / TOOL_ID / EXE


def test_setup_starts_the_launcher_through_explorer():
    """Started by Setup itself, it would inherit RedirectionGuard and lose the tools' permanent path."""
    script = (Path(__file__).parents[1] / "packaging" / "reefkit.iss").read_text(encoding="utf-8-sig")
    run = script.split("[Run]", 1)[1].split("[Code]", 1)[0]
    assert '''Filename: "{win}\\explorer.exe"; Parameters: """{app}\\{#AppExe}""";''' in run


def test_the_installer_and_the_launcher_agree_on_the_requests():
    script = (Path(__file__).parents[1] / "packaging" / "reefkit.iss").read_text(encoding="utf-8-sig")
    apps = [app for app in SHIPPED_CATALOG_DATA["applications"] if app["status"] == "available"]
    values = {TOOL_ID: "InstallTools"} | {app["id"]: f"Install-{app['id']}" for app in apps if app["id"] != TOOL_ID}
    # One box and one registry value per available application, none for the others.
    written = re.findall(rf'Subkey: "{re.escape(windows.SETUP_KEY)}"; ValueType: string; ValueName: "([^"]+)"', script)
    assert sorted(written) == sorted(values.values())
    assert len(re.findall(r'^Name: "[a-z]+"; Description: "\{cm:\w+App\}"', script, re.M)) == len(values)
    # "Already installed" looks where the launcher looks.
    for app in apps:
        if "installer" not in app["install"]:
            continue
        setup = app["install"]["installer"]
        folder = setup["defaultDirectory"].removeprefix("%LOCALAPPDATA%\\Programs\\")
        call = f"'{app['id']}', '{setup['appId']}', '{folder}', '{app['executable']['name']}'"
        assert call in script
    tool = next(app for app in apps if app["id"] == TOOL_ID)
    assert f"'{TOOL_ID}', '', '', '{tool['executable']['name']}'" in script


def test_requests_left_by_the_installer_are_queued_once(ctl, monkeypatch):
    monkeypatch.setattr(windows, "take_setup_request", lambda app_id: app_id in ("coralpick", TOOL_ID))
    ctl.settings.requested_installs = [TOOL_ID]
    ctl._take_setup_requests()
    assert sorted(ctl.settings.requested_installs) == ["coralpick", TOOL_ID]


def test_a_waiting_request_of_1_2_0_is_kept(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"tool_install_requested": true}', encoding="utf-8")
    assert Settings.load(path).requested_installs == [TOOL_ID]


def test_the_journal_button_opens_the_latest_log_and_the_menu_the_others(ctl, transport, page, monkeypatch):
    install_tool(ctl, transport)
    opened, shown = [], []
    monkeypatch.setattr(windows, "open_folder", opened.append)
    monkeypatch.setattr(windows, "reveal", shown.append)
    folder = tools_cli.log_dir(page.cli().env)
    folder.mkdir(parents=True, exist_ok=True)
    for age, name in enumerate(("octotap", "shrimpit")):
        (folder / f"{name}.log").write_text("x", encoding="utf-8")
        os.utime(folder / f"{name}.log", (1_000 + age, 1_000 + age))
    page._open_log()
    assert [path.name for path in opened] == ["shrimpit.log"]
    actions = {action.text(): action for action in page.log_menu().actions() if action.text()}
    assert list(actions) == ["Journal de Shrimp'It", "Journal de OctoTap", "Ouvrir l'emplacement du fichier"]
    actions["Ouvrir l'emplacement du fichier"].trigger()
    assert [path.name for path in shown] == ["shrimpit.log"]


def test_every_compatible_application_says_what_an_assistant_can_do(catalogue):
    for app_id in catalogue.get(TOOL_ID).compatible_apps:
        info = tools.CONNECTORS.get(app_id)
        assert info is not None and info.actions, app_id  # no connector without its « ? » bubble
