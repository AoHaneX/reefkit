"""Ask the installed ReefKit Tools about its connectors and change its permissions, through its own CLI.

No Qt. Every call is a blocking subprocess: run it in a worker. Arguments are passed as a list, never through a
shell, and every call has a timeout. The configuration file is only ever changed by ReefKit Tools itself.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from reefkit_launcher.core.tools import MCP_ARGUMENT

TIMEOUT_S = 40  # the frozen executable is slow on its first start (antivirus scan)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_CONNECTOR_ID = re.compile(r"[a-z][a-z0-9_-]*")

# State reported by ReefKit Tools -> what the page says.
STATES = {
    "available": "Disponible",
    "not_installed": "Non installé",
    "not_configured": "Non configuré",
    "disabled": "Désactivé",
    "incompatible": "Version incompatible",
    "connection_error": "Erreur de connexion",
}

# What the user can do about a state (ReefKit Tools' own detail is shown as a tooltip).
SOLUTIONS = {
    "not_installed": "Installez l'application correspondante, puis actualisez les connecteurs.",
    "not_configured": "Terminez la configuration (dossier autorisé, adresse ou jeton) : voir la documentation.",
    "disabled": "Activez le connecteur pour que les assistants puissent l'utiliser.",
    "incompatible": "Mettez à jour l'application et ReefKit Tools.",
    "connection_error": "Vérifiez que l'application répond, puis actualisez les connecteurs.",
}

_MCP_HANDSHAKE = (
    {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "reefkit-launcher", "version": "1"},
        },
    },
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
)


class ToolsCliError(Exception):
    """A message that can be shown to the user as is."""


@dataclass(frozen=True)
class Connector:
    id: str
    name: str
    state: str
    version: str | None = None
    detail: str = ""
    read_only: bool = False
    tools: tuple[str, ...] = ()
    extra: dict = field(default_factory=dict)

    @property
    def state_label(self) -> str:
        return STATES.get(self.state, self.state)

    @property
    def features(self) -> int:
        """Usable features: none unless the connector is available."""
        return len(self.tools) if self.state == "available" else 0


@dataclass(frozen=True)
class Snapshot:
    connectors: tuple[Connector, ...]
    allowed_dirs: tuple[str, ...]  # folders Shrimp'It may read and write
    config_path: str = ""


def parse_connectors(data: object) -> tuple[Connector, ...]:
    if not isinstance(data, list):
        raise ToolsCliError("Réponse inattendue de ReefKit Tools.")
    result = []
    for row in data:
        if not isinstance(row, dict) or not _CONNECTOR_ID.fullmatch(str(row.get("id", ""))):
            continue
        tools = row.get("tools")
        extra = row.get("extra")
        result.append(
            Connector(
                id=row["id"],
                name=str(row.get("name") or row["id"]),
                state=str(row.get("state") or "connection_error"),
                version=str(row["version"]) if row.get("version") else None,
                detail=str(row.get("detail") or ""),
                read_only=bool(row.get("read_only")),
                tools=tuple(str(name) for name in tools) if isinstance(tools, list) else (),
                extra=extra if isinstance(extra, dict) else {},
            )
        )
    return tuple(result)


@dataclass(frozen=True)
class Check:
    label: str
    ok: bool | None  # None: ReefKit cannot verify it, the user has to
    detail: str = ""


def diagnose(cli: ToolsCli, installed_version: str) -> list[Check]:
    """Every check that can really be made from here; an assistant's configuration is never claimed."""
    checks = [Check("ReefKit Tools installé", True, f"Version {installed_version}")]
    if not cli.executable.is_file():
        return [*checks, Check("Exécutable accessible", False, "Introuvable : réinstallez ReefKit Tools.")]
    checks.append(Check("Exécutable accessible", True, str(cli.executable)))
    try:
        checks.append(Check("Réponse à --version", True, cli.version()))
    except ToolsCliError as error:
        hint = f"{error} Un antivirus peut le bloquer ; sinon réinstallez ReefKit Tools."
        return [*checks, Check("Réponse à --version", False, hint)]
    try:
        checks.append(Check("Serveur MCP opérationnel", True, f"{cli.mcp_tool_count()} outil(s) annoncé(s)"))
    except ToolsCliError as error:
        checks.append(Check("Serveur MCP opérationnel", False, str(error)))
    try:
        connectors = cli.snapshot().connectors
    except ToolsCliError as error:
        checks.append(Check("Connecteurs", False, str(error)))
    else:
        available = sum(1 for item in connectors if item.state == "available")
        checks.append(Check("Connecteurs disponibles", available > 0, f"{available} sur {len(connectors)}"))
        for item in connectors:
            if item.state in ("not_configured", "incompatible", "connection_error"):
                checks.append(Check(item.name, False, f"{item.state_label}. {SOLUTIONS[item.state]}"))
    checks.append(
        Check(
            "Assistant IA : installation, configuration et connexion",
            None,
            "ReefKit ne lit pas la configuration de vos assistants. Pour vérifier la connexion réelle, "
            "envoyez-leur la phrase ci-dessous.",
        )
    )
    return checks


def log_dir(env: dict[str, str]) -> Path | None:
    """Where ReefKit Tools writes its logs (same rules as its ``tools_home``)."""
    if env.get("REEFKIT_TOOLS_HOME"):
        return Path(env["REEFKIT_TOOLS_HOME"]) / "logs"
    local = env.get("LOCALAPPDATA")
    return Path(local) / "ReefKit" / "Tools" / "logs" if local else None


class ToolsCli:
    def __init__(
        self,
        executable: Path,
        home: Path | None = None,  # isolated data folder (launcher sandbox): the real configuration is left alone
        run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    ) -> None:
        self.executable = executable
        self.env = dict(os.environ)
        if home is not None:
            self.env["REEFKIT_TOOLS_HOME"] = str(home)
        self._run_fn = run

    def _run(self, args: list[str], stdin: str | None = None) -> subprocess.CompletedProcess:
        options: dict = {"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}
        try:
            return self._run_fn(
                [str(self.executable), *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=TIMEOUT_S,
                check=False,
                env=self.env,
                creationflags=NO_WINDOW,
                **options,
            )
        except subprocess.TimeoutExpired as error:
            raise ToolsCliError(f"ReefKit Tools n'a pas répondu en {TIMEOUT_S} secondes.") from error
        except OSError as error:
            raise ToolsCliError("ReefKit Tools n'a pas pu être lancé.") from error

    def _json(self, *args: str) -> object:
        done = self._run([*args, "--json"])
        try:
            data = json.loads(done.stdout)
        except ValueError as error:
            raise ToolsCliError(f"ReefKit Tools a échoué (code {done.returncode}).") from error
        if isinstance(data, dict) and isinstance(data.get("error"), dict):
            raise ToolsCliError(f"ReefKit Tools : {data['error'].get('message') or 'erreur sans détail'}")
        if done.returncode:
            raise ToolsCliError(f"ReefKit Tools a échoué (code {done.returncode}).")
        return data

    def version(self) -> str:
        done = self._run(["--version"])
        words = done.stdout.split()
        if done.returncode or not words:
            raise ToolsCliError("ReefKit Tools ne répond pas à --version.")
        return words[-1]

    def snapshot(self) -> Snapshot:
        connectors = parse_connectors(self._json("connectors", "list"))
        config = self._json("config", "show")
        dirs: object = []
        path = ""
        if isinstance(config, dict):
            path = str(config.get("path") or "")
            sections = config.get("connectors")
            if isinstance(sections, dict) and isinstance(sections.get("shrimpit"), dict):
                dirs = sections["shrimpit"].get("allowed_dirs")
        return Snapshot(connectors, tuple(str(d) for d in dirs) if isinstance(dirs, list) else (), path)

    def mcp_tool_count(self) -> int:
        """Start the MCP server as a client would, list its tools and let it stop at end of input."""
        stdin = "".join(json.dumps(message) + "\n" for message in _MCP_HANDSHAKE)
        done = self._run([MCP_ARGUMENT], stdin=stdin)
        for line in done.stdout.splitlines():
            try:
                message = json.loads(line)
                if message.get("id") == 2:
                    return len(message["result"]["tools"])
            except (ValueError, AttributeError, KeyError, TypeError):
                continue
        raise ToolsCliError("Le serveur MCP n'a pas répondu à la demande de connexion.")

    # --- permissions: only ever called after an explicit action of the user --------------------------------

    @staticmethod
    def _id(connector: str) -> str:
        if not _CONNECTOR_ID.fullmatch(connector):
            raise ToolsCliError("Identifiant de connecteur invalide.")
        return connector

    def set_enabled(self, connector: str, enabled: bool) -> None:
        self._json("connectors", "enable" if enabled else "disable", self._id(connector))

    def set_read_only(self, connector: str, read_only: bool) -> None:
        self._json("connectors", "read-only", self._id(connector), "on" if read_only else "off")

    def add_dir(self, folder: str) -> None:
        folder = self._folder(folder)
        if Path(folder) == Path(Path(folder).anchor):
            raise ToolsCliError("Un disque entier ne peut pas être autorisé : choisissez un dossier.")
        self._json("config", "add-dir", folder)

    def remove_dir(self, folder: str) -> None:
        self._json("config", "remove-dir", self._folder(folder))

    @staticmethod
    def _folder(folder: str) -> str:
        if not Path(folder).is_absolute():  # also keeps a value from being read as an option
            raise ToolsCliError("Choisissez un dossier avec son chemin complet.")
        return folder
