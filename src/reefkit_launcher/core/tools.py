"""What the page of a GUI-less tool shows: the commands that connect it to an AI assistant, and its compatible apps.

No Qt, no file access. The launcher never edits another program's configuration: it only builds text the user
copies. The executable path is the one recorded at install time; it lives in ``Apps/<id>/versions/<X.Y.Z>/`` and
therefore changes with every update (see docs/ARCHITECTURE.md, « Outils sans interface »).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from reefkit_launcher.core.catalog import AppEntry
from reefkit_launcher.core.library import AppView

SERVER_NAME = "reefkit"  # name under which an assistant registers the MCP server
MCP_ARGUMENT = "mcp"


def _quoted(executable: Path) -> str:
    text = str(executable)
    if '"' in text:  # impossible in a Windows path; refuse rather than build an ambiguous command line
        raise ValueError("chemin d'exécutable invalide")
    return f'"{text}"'


def mcp_command(executable: Path) -> str:
    """The command line an MCP client runs to start the server (stdio)."""
    return f"{_quoted(executable)} {MCP_ARGUMENT}"


def claude_code_command(executable: Path) -> str:
    return f"claude mcp add --transport stdio --scope user {SERVER_NAME} -- {mcp_command(executable)}"


def codex_command(executable: Path) -> str:
    return f"codex mcp add {SERVER_NAME} -- {mcp_command(executable)}"


def json_snippet(executable: Path) -> str:
    """The ``mcpServers`` member of Claude Desktop / Antigravity style files; backslashes escaped by ``json``."""
    command = json.dumps(str(executable), ensure_ascii=False)
    return f'"{SERVER_NAME}": {{"command": {command}, "args": ["{MCP_ARGUMENT}"]}}'


@dataclass(frozen=True)
class Connection:
    key: str
    title: str
    text: str


def connections(executable: Path) -> list[Connection]:
    """Every copyable command, in display order."""
    return [
        Connection("mcp", "Ligne de commande du serveur MCP", mcp_command(executable)),
        Connection("claude-code", "Claude Code", claude_code_command(executable)),
        Connection("codex", "Codex", codex_command(executable)),
        Connection(
            "json",
            "Claude Desktop, Google Antigravity : à ajouter dans « mcpServers » du fichier JSON",
            json_snippet(executable),
        ),
    ]


class Presence(Enum):
    INSTALLED = "Installée"
    NOT_INSTALLED = "Non installée"
    NOT_IN_CATALOGUE = "Pas encore dans la bibliothèque"


@dataclass(frozen=True)
class CompatibleApp:
    app_id: str
    name: str
    presence: Presence
    version: str | None = None


def compatible_apps(tool: AppEntry, views: Mapping[str, AppView]) -> list[CompatibleApp]:
    """The tool's compatible applications and whether the launcher sees each one installed (no network)."""
    result = []
    for app_id in tool.compatible_apps:
        view = views.get(app_id)
        if view is None:
            result.append(CompatibleApp(app_id, app_id, Presence.NOT_IN_CATALOGUE))
        elif view.installation is not None:
            result.append(CompatibleApp(app_id, view.app.display_name, Presence.INSTALLED, view.installation.version))
        else:
            result.append(CompatibleApp(app_id, view.app.display_name, Presence.NOT_INSTALLED))
    return result
