"""Texts that connect an AI assistant to ReefKit Tools, and the applications it works with.

No Qt, no file access, no network: everything is built from the executable path, so it works offline. The
launcher never edits another program's configuration: the user pastes the prompt into their assistant, or the
commands by hand. The path is the stable launch point (``core/stable_path.py``), which survives updates (see
docs/ARCHITECTURE.md, « Outils sans interface »).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path

from reefkit_launcher.core.catalog import AppEntry
from reefkit_launcher.core.library import AppView

TOOL_ID = "reefkit-tools"  # the catalogue entry that has its own page instead of a library tile
SERVER_NAME = "reefkit"  # name under which an assistant registers the MCP server
MCP_ARGUMENT = "mcp"
CHECK_SENTENCE = (
    "Appelle reefkit_status et indique-moi les applications ReefKit disponibles ainsi que leurs fonctionnalités."
)

# Only clients that start a local stdio MCP server; a browser-only assistant cannot.
CLIENTS = (
    ("claude-code", "Claude Code"),
    ("claude-desktop", "Claude Desktop"),
    ("codex", "Codex"),
    ("antigravity", "Google Antigravity"),
    ("grok", "Grok Build"),
    ("other", "Autre client MCP"),
)
DETECT = "detect"  # prompt only: the agent finds the installed assistants itself

_DESKTOP_FILES = (
    "claude_desktop_config.json, dans %APPDATA%\\Claude\\ (version classique), "
    "%LOCALAPPDATA%\\Packages\\Claude_*\\LocalCache\\Roaming\\Claude\\ (version Microsoft Store) "
    "ou %LOCALAPPDATA%\\Claude-Data\\claude_*\\"
)
_ANTIGRAVITY_FILE = "%USERPROFILE%\\.gemini\\config\\mcp_config.json"


def client_label(client: str) -> str:
    return dict(CLIENTS)[client]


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


def grok_command(executable: Path) -> str:
    return f"grok mcp add -s user {SERVER_NAME} -- {mcp_command(executable)}"


def codex_command(executable: Path) -> str:
    return f"codex mcp add {SERVER_NAME} -- {mcp_command(executable)}"


def json_snippet(executable: Path) -> str:
    """The ``mcpServers`` member of Claude Desktop / Antigravity style files; backslashes escaped by ``json``."""
    command = json.dumps(str(executable), ensure_ascii=False)
    return f'"{SERVER_NAME}": {{"command": {command}, "args": ["{MCP_ARGUMENT}"]}}'


def json_config(executable: Path) -> str:
    """A whole JSON file holding only ReefKit, for a client that has no server yet."""
    return '{\n  "mcpServers": {\n    ' + json_snippet(executable) + "\n  }\n}"


def toml_config(executable: Path) -> str:
    """Codex ``config.toml`` table; a JSON string is a valid TOML basic string."""
    command = json.dumps(str(executable), ensure_ascii=False)
    return f'[mcp_servers.{SERVER_NAME}]\ncommand = {command}\nargs = ["{MCP_ARGUMENT}"]'


@dataclass(frozen=True)
class Step:
    """One instruction of the manual setup, with the text to copy when there is one."""

    title: str
    text: str | None = None


def manual_steps(client: str, executable: Path) -> list[Step]:
    """Manual setup of ``client``, in order."""
    path = Step("Chemin permanent du serveur (il survit aux mises à jour)", str(executable))
    check = Step("Redémarrez l'assistant, puis demandez-lui de vérifier la connexion", CHECK_SENTENCE)
    merge = "Si le fichier contient déjà « mcpServers », ajoutez-y uniquement cette entrée, sans retirer les autres"
    if client == "claude-code":
        steps = [
            Step("Dans un terminal, ajoutez le serveur", claude_code_command(executable)),
            Step("Vérifiez qu'il répond", "claude mcp list"),
        ]
    elif client == "codex":
        steps = [
            Step("Dans un terminal, ajoutez le serveur", codex_command(executable)),
            Step("Ou ajoutez ceci à %USERPROFILE%\\.codex\\config.toml (après une copie)", toml_config(executable)),
            Step("Vérifiez qu'il est enregistré", f"codex mcp get {SERVER_NAME}"),
        ]
    elif client == "grok":
        steps = [
            Step("Dans un terminal, ajoutez le serveur", grok_command(executable)),
            Step("Ou ajoutez ceci à %USERPROFILE%\\.grok\\config.toml (après une copie)", toml_config(executable)),
            Step("Vérifiez qu'il répond", f"grok mcp doctor {SERVER_NAME}"),
        ]
    elif client in ("claude-desktop", "antigravity"):
        where = _DESKTOP_FILES if client == "claude-desktop" else _ANTIGRAVITY_FILE
        steps = [
            Step(f"Faites une copie du fichier de configuration, puis ouvrez-le : {where}"),
            Step(merge, json_snippet(executable)),
            Step("Si le fichier est vide ou n'existe pas, collez ce contenu", json_config(executable)),
        ]
    else:
        steps = [
            Step("Le client doit savoir lancer un serveur MCP local (stdio). Commande", mcp_command(executable)),
            Step("Format JSON courant", json_config(executable)),
        ]
    return [path, *steps, check]


def _client_instructions(client: str, executable: Path) -> str:
    if client == "claude-code":
        return (
            f"Assistant à configurer : Claude Code (fichier %USERPROFILE%\\.claude.json). Utilise la commande "
            f"officielle : {claude_code_command(executable)}\nContrôle : `claude mcp list`. Une nouvelle session "
            "est nécessaire pour voir les outils."
        )
    if client == "claude-desktop":
        return (
            f"Assistant à configurer : Claude Desktop. Fichier : {_DESKTOP_FILES}. Ajoute dans « mcpServers » : "
            f"{json_snippet(executable)}\nClaude Desktop doit être quitté complètement (icône près de l'horloge) "
            "puis relancé."
        )
    if client == "codex":
        return (
            f"Assistant à configurer : Codex (fichier %USERPROFILE%\\.codex\\config.toml). Utilise la commande "
            f"officielle : {codex_command(executable)}\nContrôle : `codex mcp get {SERVER_NAME}`. Une nouvelle "
            "session est nécessaire."
        )
    if client == "antigravity":
        return (
            f"Assistant à configurer : Google Antigravity. Fichier : {_ANTIGRAVITY_FILE}. Ajoute dans "
            f"« mcpServers » : {json_snippet(executable)}\nAntigravity doit être redémarré."
        )
    if client == "grok":
        return (
            f"Assistant à configurer : Grok Build (fichier %USERPROFILE%\\.grok\\config.toml). Utilise la commande "
            f"officielle : {grok_command(executable)}\nContrôle : `grok mcp doctor {SERVER_NAME}`."
        )
    if client == "other":
        return (
            "Assistant à configurer : toi-même, si ton client sait lancer un serveur MCP local (stdio). Repère "
            f"son fichier de configuration et ajoute l'équivalent de : {json_snippet(executable)}\nIndique s'il "
            "faut redémarrer le client."
        )
    return (
        "Détecte les assistants installés parmi Claude Code, Claude Desktop, Codex, Google Antigravity et Grok Build, "
        "annonce ce que tu as trouvé et demande-moi lesquels configurer avant de modifier quoi que ce soit.\n"
        f"- Claude Code : {claude_code_command(executable)}\n"
        f"- Codex : {codex_command(executable)}\n"
        f"- Grok Build : {grok_command(executable)}\n"
        f"- Claude Desktop ({_DESKTOP_FILES}) et Antigravity ({_ANTIGRAVITY_FILE}) : dans « mcpServers », "
        f"{json_snippet(executable)}\nIndique quels clients redémarrer."
    )


def connection_prompt(client: str, executable: Path, version: str | None = None) -> str:
    """The text the user pastes into their assistant. Holds no secret, only the server's path."""
    installed = f" (version installée au moment de la copie : {version})" if version else ""
    return f"""Configure le serveur MCP « ReefKit Tools » pour moi, sans rien casser de ma configuration actuelle.

Serveur : {SERVER_NAME}
Exécutable (chemin permanent, il survit aux mises à jour) : {executable}
Argument de lancement : {MCP_ARGUMENT}

{_client_instructions(client, executable)}

Règles à respecter strictement :
1. Vérifie que l'exécutable existe et que `{_quoted(executable)} --version` répond{installed}. Sinon arrête-toi et \
dis-moi d'installer « ReefKit Tools » depuis ReefKit Launcher.
2. Lis les configurations existantes avant toute modification. Si une entrée « {SERVER_NAME} » existe déjà et \
pointe sur ce chemin, ne change rien.
3. Avant de modifier un fichier, copie-le sous le même nom suivi de « .avant-reefkit ». Ne réécris jamais le \
fichier entier : ajoute seulement l'entrée « {SERVER_NAME} », conserve tous les autres serveurs et réglages, et \
garde un JSON ou TOML valide.
4. N'affiche et ne recopie aucun jeton, mot de passe ou variable d'environnement rencontré dans ces fichiers.
5. Signale les doublons (un serveur Shrimp'It individuel : « shrimpit », « shrimpit-mcp », extension ou \
.mcp.json de projet). Propose de les désactiver, mais ne supprime rien toi-même.
6. N'autorise l'accès à aucun dossier et ne change aucune permission de ReefKit Tools sans que je te le demande.
7. Si tu ne peux pas modifier de fichiers ou exécuter de commandes, donne-moi les étapes à faire à la main.
8. Pour finir, lance `{_quoted(executable)} doctor`, dis-moi s'il faut redémarrer, puis appelle l'outil \
reefkit_status (après redémarrage si nécessaire) et résume : fichiers modifiés, sauvegardes, ce qui est vérifié \
et ce qui ne l'est pas."""


@dataclass(frozen=True)
class ConnectorInfo:
    name: str
    features: str  # what an assistant can do
    needs: str  # what the user has to allow
    pitch: str  # shown after installing the application
    actions: tuple[str, ...] = ()  # the « ? » bubble: what an assistant can do, one line each


CONNECTORS = {
    "shrimpit": ConnectorInfo(
        "Shrimp'It",
        "Compresser, convertir, redimensionner et agrandir des images, dans les dossiers autorisés.",
        "Les dossiers que vous choisissez ; les résultats sont de nouveaux fichiers.",
        "Compressez, convertissez et redimensionnez vos images directement depuis votre assistant grâce à "
        "ReefKit Tools.",
        (
            "Compresser des images et choisir la qualité.",
            "Convertir d'un format à un autre.",
            "Redimensionner et agrandir.",
            "Écrire les résultats dans de nouveaux fichiers, sans toucher aux originaux.",
        ),
    ),
    "claminder": ConnectorInfo(
        "Claminder",
        "Consulter et préparer vos tâches, votre planning et vos rappels, selon les permissions.",
        "La lecture seule par défaut ; les modifications se débloquent séparément.",
        "Consultez et préparez vos tâches directement depuis votre assistant grâce à ReefKit Tools.",
        (
            "Consulter vos tâches, votre planning et vos rappels.",
            "Préparer des changements que vous validez avant qu'ils soient appliqués.",
            "Rester en lecture seule tant que vous n'avez pas débloqué les modifications.",
        ),
    ),
    "octotap": ConnectorInfo(
        "OctoTap",
        "Créer, valider et exporter des macros dans des fichiers à importer dans OctoTap.",
        "Aucun dossier à choisir : les fichiers sont écrits dans l'espace de ReefKit Tools.",
        "Préparez vos macros OctoTap avec votre assistant grâce à ReefKit Tools.",
        (
            "Lister vos macros et en lire le détail.",
            "Créer, dupliquer et valider une macro.",
            "Exporter des macros dans un fichier à importer dans OctoTap.",
            "Ne rien lancer : c'est toujours vous qui démarrez l'automatisation.",
        ),
    ),
    "manta-layers": ConnectorInfo(
        "Manta Layers",
        "Inspecter, aperçu et modifier vos projets à calques, et exporter les images, dans les dossiers autorisés.",
        "Les dossiers que vous choisissez ; une modification se prépare d'abord et demande votre accord.",
        "Faites retoucher et exporter vos projets Manta Layers par votre assistant grâce à ReefKit Tools.",
        (
            "Ouvrir un projet et lister ses calques.",
            "Afficher l'aperçu d'un calque, d'une zone ou de l'image entière.",
            "Préparer des modifications, que vous validez avant qu'elles soient appliquées.",
            "Créer un projet et générer des variantes d'une composition.",
            "Exporter le projet ou ses calques en images.",
        ),
    ),
    "jellytimer": ConnectorInfo(
        "JellyTimer",
        "Lancer et suivre des minuteurs, alarmes, chronomètres et sessions Pomodoro depuis votre assistant.",
        "Aucun dossier à choisir ; importer un son ou exporter demande un dossier autorisé.",
        "Réglez vos minuteurs et vos alarmes avec votre assistant grâce à ReefKit Tools.",
        (
            "Démarrer, ajuster et arrêter des minuteurs.",
            "Créer et modifier des alarmes.",
            "Lancer un chronomètre, une session Pomodoro ou une sieste.",
            "Gérer vos programmes et vos sons, consulter l'historique.",
            "Demander confirmation avant toute modification de ce que vous avez enregistré.",
        ),
    ),
    "coralpick": ConnectorInfo(
        "CoralPick",
        "Extraire les couleurs d'une image, gérer vos palettes, vérifier un contraste et exporter un thème.",
        "Les dossiers que vous choisissez pour les images et les exports ; remplacer une palette demande votre accord.",
        "Créez et exportez vos palettes directement depuis votre assistant grâce à ReefKit Tools.",
        (
            "Extraire les couleurs dominantes d'une image.",
            "Créer, enregistrer, charger et exporter des palettes.",
            "Proposer des harmonies et comparer deux couleurs.",
            "Vérifier le contraste entre deux couleurs.",
        ),
    ),
}


SNOOZE = timedelta(days=14)  # « Plus tard » on a suggestion


def connector_info(app_id: str, views: Mapping[str, AppView]) -> ConnectorInfo | None:
    """What an assistant can do with this application; ``None`` when the catalogue does not declare it."""
    tool, view = views.get(TOOL_ID), views.get(app_id)
    if tool is None or view is None or app_id not in tool.app.compatible_apps:
        return None
    name = view.app.display_name
    return CONNECTORS.get(app_id) or ConnectorInfo(
        name,
        f"Utiliser {name} depuis votre assistant.",
        "Selon les réglages de ReefKit Tools.",
        f"Utilisez {name} directement depuis votre assistant grâce à ReefKit Tools.",
    )


def suggestion(app_id: str, views: Mapping[str, AppView], settings, now: datetime) -> str | None:
    """After a first installation: ``"discover"`` the tool, ``"configure"`` it, or say nothing."""
    if not settings.tool_suggestions or now.isoformat(timespec="seconds") < settings.tool_suggestion_after:
        return None
    if connector_info(app_id, views) is None:
        return None
    return "configure" if views[TOOL_ID].installation else "discover"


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
