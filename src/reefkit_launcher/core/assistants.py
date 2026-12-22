"""The AI assistants ReefKit can connect to ReefKit Tools: detection, connection, repair, disconnection.

No Qt. One :class:`Assistant` entry describes a client (where it lives, where its configuration is); everything
else is shared, so adding one is adding an entry. Files are only changed through ``core/mcp_config.py``, or
through the client's own command when it is a real executable (never a script, never a shell). Nothing here
starts, stops or restarts an assistant, and nothing is changed without the user asking for it.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from reefkit_launcher.core import mcp_config, windows
from reefkit_launcher.core.mcp_config import Backups, Change, ConfigError, Document
from reefkit_launcher.core.tools import MCP_ARGUMENT, SERVER_NAME

log = logging.getLogger(__name__)

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CLI_TIMEOUT_S = 60
SHRIMPIT_NAMES = ("shrimpit", "shrimpit-mcp")


class State(Enum):
    NOT_DETECTED = "Non détecté"
    AVAILABLE = "Disponible"  # installed, no configuration file yet
    NOT_CONFIGURED = "Non configuré"
    CONFIGURED = "Configuré"
    RESTART = "Redémarrage nécessaire"
    VERIFIED = "Connexion vérifiée"
    WRONG = "Configuration incorrecte"
    INCOMPATIBLE = "Incompatible"


@dataclass(frozen=True)
class Environment:
    """The user's folders and the two system calls used; tests and the sandbox replace all of them."""

    home: Path
    appdata: Path
    local: Path
    which: Callable[[str], str | None] = shutil.which
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run
    package_root: Callable[[str], Path | None] = windows.package_root

    @classmethod
    def system(cls) -> Environment:
        home = Path.home()
        return cls(
            home,
            Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming"),
            Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local"),
        )

    @classmethod
    def isolated(cls, root: Path) -> Environment:
        """A made-up profile under ``root``: the sandbox never reads nor writes a real configuration."""
        return cls(
            root,
            root / "AppData" / "Roaming",
            root / "AppData" / "Local",
            which=lambda name: None,
            package_root=lambda name: None,
        )

    def paths(self, pattern: str) -> list[Path]:
        """``{home}/…``, ``{appdata}/…`` or ``{local}/…``, with ``*`` wildcards: the existing matches."""
        root_name, _, rest = pattern.partition("/")
        root = {"{home}": self.home, "{appdata}": self.appdata, "{local}": self.local}[root_name]
        if "*" not in rest:
            return [root / rest] if (root / rest).exists() else []
        try:
            return sorted(root.glob(rest))
        except OSError:
            return []

    def expand(self, pattern: str) -> Path:
        root_name, _, rest = pattern.partition("/")
        return {"{home}": self.home, "{appdata}": self.appdata, "{local}": self.local}[root_name] / rest


@dataclass(frozen=True)
class Assistant:
    key: str
    label: str
    configs: tuple[str, ...]  # possible configuration files; the first one without "*" is the default
    markers: tuple[str, ...]  # any of these present means the assistant is installed
    restart: str  # what to do after a change
    cli: str | None = None  # the client's own command (« <cli> mcp add / remove »), used when a real .exe
    binaries: tuple[str, ...] = ()  # where that command is installed when it is not on the PATH
    extra: Mapping = field(default_factory=dict)  # members of a new entry besides command and args
    disabled: tuple[str, bool] | None = None  # how an entry is switched off without removing it
    live: tuple[str, ...] = ()  # profile folders the client really reads: configured even without a file yet
    reads: str = ""  # another assistant whose configuration this one also reads
    package: tuple[str, str] | None = None  # Store package and the logo inside it
    programs: tuple[str, ...] = ()  # programs whose own icon stands for the assistant


# The logos are read from the installed applications: no brand file is shipped with ReefKit.
CLAUDE_LOGO = ("Claude", "assets/Square44x44Logo.targetsize-256_altform-unplated.png")
CLAUDE_PROGRAMS = ("{local}/AnthropicClaude/claude.exe",)

ASSISTANTS: tuple[Assistant, ...] = (
    Assistant(
        "claude-code",
        "Claude Code",
        configs=("{home}/.claude.json",),
        markers=("{home}/.claude.json", "{home}/.claude"),
        restart="Ouvrez une nouvelle session Claude Code.",
        cli="claude",
        binaries=("{home}/.local/bin/claude.exe",),
        extra={"type": "stdio"},
        package=CLAUDE_LOGO,
        programs=CLAUDE_PROGRAMS,
    ),
    Assistant(
        "claude-desktop",
        "Claude Desktop",
        # The documented file, the Microsoft Store one and the one newer builds read: every existing one is written.
        configs=(
            "{appdata}/Claude/claude_desktop_config.json",
            "{local}/Packages/Claude_*/LocalCache/Roaming/Claude/claude_desktop_config.json",
            "{local}/Claude-Data/claude_*/claude_desktop_config.json",
        ),
        markers=("{local}/Packages/Claude_*", "{local}/AnthropicClaude", "{appdata}/Claude"),
        restart="Quittez complètement Claude Desktop (icône près de l'horloge), puis relancez-le.",
        live=("{local}/Claude-Data/claude_*",),
        package=CLAUDE_LOGO,
        programs=CLAUDE_PROGRAMS,
    ),
    Assistant(
        "codex",
        "Codex",
        configs=("{home}/.codex/config.toml",),
        markers=("{home}/.codex", "{local}/Packages/OpenAI.Codex_*"),
        restart="Redémarrez Codex ou ouvrez une nouvelle session.",
        cli="codex",
        binaries=("{local}/Programs/OpenAI/Codex/bin/codex.exe",),
        disabled=("enabled", False),
        package=("OpenAI.Codex", "assets/Square44x44Logo.targetsize-256_altform-unplated.png"),
    ),
    Assistant(
        "antigravity",
        "Google Antigravity",
        configs=("{home}/.gemini/config/mcp_config.json",),
        markers=(
            "{local}/Programs/antigravity",
            "{local}/Programs/Antigravity IDE",
            "{local}/agy/bin/agy.exe",
            "{home}/.gemini/antigravity*",
        ),
        restart="Redémarrez Antigravity.",
        disabled=("disabled", True),
        programs=(
            "{local}/Programs/antigravity/Antigravity.exe",
            "{local}/Programs/Antigravity IDE/Antigravity IDE.exe",
        ),
    ),
    Assistant(
        "grok",
        "Grok Build",
        configs=("{home}/.grok/config.toml",),
        markers=("{home}/.grok",),
        restart="Ouvrez une nouvelle session Grok Build.",
        cli="grok",
        binaries=("{home}/.grok/bin/grok.exe",),
        disabled=("enabled", False),
        reads="claude-code",
    ),
)


def assistant(key: str) -> Assistant:
    return next(item for item in ASSISTANTS if item.key == key)


@dataclass(frozen=True)
class Duplicate:
    name: str
    path: Path
    extension: bool = False  # a Claude Desktop extension rather than a server entry

    @property
    def label(self) -> str:
        return f"l'extension « {self.name} »" if self.extension else f"le serveur « {self.name} »"


@dataclass(frozen=True)
class Status:
    key: str
    state: State
    targets: tuple[Path, ...] = ()
    problem: str = ""
    duplicates: tuple[Duplicate, ...] = ()
    configured: bool = False  # a « reefkit » entry exists, right or wrong
    can_restore: bool = False

    @property
    def present(self) -> bool:
        return self.state is not State.NOT_DETECTED


def targets(env: Environment, item: Assistant, custom: str | None = None) -> list[Path]:
    """The configuration files to read and write: the existing ones, else where the client expects it."""
    if custom:
        return [Path(custom)]
    found = [path for pattern in item.configs for path in env.paths(pattern)]
    name = item.configs[0].rpartition("/")[2]
    found += [folder / name for pattern in item.live for folder in env.paths(pattern) if folder / name not in found]
    if found:
        return found
    for pattern in item.configs:  # a profile folder without its file yet
        if "*" in pattern:
            folder, _, name = pattern.rpartition("/")
            folders = env.paths(folder)
            if folders:
                return [folders[0] / name]
    return [env.expand(next(pattern for pattern in item.configs if "*" not in pattern))]


def detected(env: Environment, item: Assistant, custom: str | None = None) -> bool:
    if custom:
        return Path(custom).parent.is_dir()
    return command_of(env, item) is not None or any(env.paths(pattern) for pattern in item.markers)


def icon_file(env: Environment, item: Assistant) -> Path | None:
    """A picture or a program showing the assistant's logo, on this PC; ``None`` when there is none."""
    try:
        if item.package:
            root = env.package_root(item.package[0])
            if root and (root / item.package[1]).is_file():
                return root / item.package[1]
        return next((path for pattern in item.programs for path in env.paths(pattern)), None)
    except OSError:  # a protected folder: an initial is shown, detection goes on
        return None


def command_of(env: Environment, item: Assistant) -> str | None:
    """The client's command line program, on the PATH or where its installer puts it."""
    if item.cli is None:
        return None
    found = env.which(item.cli)
    return found or next((str(path) for pattern in item.binaries for path in env.paths(pattern)), None)


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.expandvars(path)))


def entry_ok(entry: object, executable: Path) -> bool:
    return (
        isinstance(entry, dict)
        and isinstance(entry.get("command"), str)
        and _norm(entry["command"]) == _norm(str(executable))
        and entry.get("args") == [MCP_ARGUMENT]
        and not entry.get("disabled")
        and entry.get("enabled", True) is not False
    )


def problem_of(entry: object, executable: Path) -> str:
    if not isinstance(entry, dict):
        return "L'entrée ReefKit a une forme inattendue."
    if entry.get("disabled") or entry.get("enabled") is False:
        return "L'entrée ReefKit est désactivée."
    command = str(entry.get("command") or "")
    if "\\apps\\reefkit-tools\\versions\\" in command.lower().replace("/", "\\"):
        return "Elle utilise un ancien chemin lié à une version, qui cessera de fonctionner après une mise à jour."
    if _norm(command) != _norm(str(executable)):
        return f"Elle pointe vers un autre programme : {command or 'aucun'}"
    return "Son réglage de lancement est incorrect."


def _is_duplicate(name: str, entry: object) -> bool:
    if name == SERVER_NAME or not isinstance(entry, dict) or entry.get("enabled") is False or entry.get("disabled"):
        return False
    program = str(entry.get("command") or "").replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name.lower() in SHRIMPIT_NAMES or program.startswith(("shrimpit-mcp", "reefkit-tools"))


def _extension_settings(config: Path) -> list[Path]:
    """Claude Desktop keeps the on/off switch of each extension beside its configuration file."""
    folder = config.parent / "Claude Extensions Settings"
    return sorted(p for p in folder.glob("*.json") if "shrimpit" in p.name.lower()) if folder.is_dir() else []


def duplicates(item: Assistant, documents: list[Document]) -> list[Duplicate]:
    result = []
    for document in documents:
        result += [
            Duplicate(name, document.path) for name, entry in document.servers.items() if _is_duplicate(name, entry)
        ]
        if item.key != "claude-desktop":
            continue
        for path in _extension_settings(document.path):
            try:
                if json.loads(path.read_text(encoding="utf-8-sig")).get("isEnabled", True):
                    result.append(Duplicate(path.stem, path, extension=True))
            except (OSError, ValueError, AttributeError):
                continue
    return result


def inspect(
    env: Environment, item: Assistant, executable: Path | None, backups: Backups, custom: str | None = None
) -> Status:
    """What is true right now, from the files alone: « Configuré » never means « connected »."""
    if not detected(env, item, custom):
        return Status(item.key, State.NOT_DETECTED)
    paths = tuple(targets(env, item, custom))
    restore = backups.latest(item.key) is not None
    try:
        documents = [mcp_config.read(path) for path in paths]
        entries = [document.servers.get(SERVER_NAME) for document in documents]
        found = tuple(duplicates(item, documents))
    except ConfigError as error:
        state = State.INCOMPATIBLE if "forme inattendue" in str(error) else State.WRONG
        return Status(item.key, state, paths, str(error), can_restore=restore)
    common = {"duplicates": found, "can_restore": restore}
    if all(entry is None for entry in entries):
        exists = any(document.raw is not None for document in documents)
        return Status(item.key, State.NOT_CONFIGURED if exists else State.AVAILABLE, paths, **common)
    if executable is None:
        return Status(item.key, State.WRONG, paths, "ReefKit Tools n'est pas installé.", configured=True, **common)
    wrong = [entry for entry in entries if entry is not None and not entry_ok(entry, executable)]
    if wrong:
        return Status(item.key, State.WRONG, paths, problem_of(wrong[0], executable), configured=True, **common)
    if any(entry is None for entry in entries):
        text = "Un de ses profils n'est pas encore configuré."
        return Status(item.key, State.WRONG, paths, text, configured=True, **common)
    return Status(item.key, State.CONFIGURED, paths, configured=True, **common)


# --- changes: only ever called after the user confirmed -----------------------------------------------------


def _new_entry(item: Assistant, old: object, executable: Path) -> dict:
    """Only what launches the server is (re)written; the user's other members of the entry are kept."""
    kept = dict(old) if isinstance(old, dict) else {}
    if "url" in kept:  # a remote entry under our name: nothing of it applies to a local program
        kept = {}
    for key in ("disabled", "enabled"):
        kept.pop(key, None)
    base = kept or dict(item.extra)
    return {**base, "command": str(executable), "args": [MCP_ARGUMENT]}


def _cli(env: Environment, item: Assistant, custom: str | None) -> str | None:
    """The client's own command, only as a real executable: a .cmd script would go through a shell."""
    if custom:
        return None
    found = command_of(env, item)
    return found if found and found.lower().endswith(".exe") else None


def _run_cli(env: Environment, command: list[str]) -> subprocess.CompletedProcess:
    try:
        return env.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=CLI_TIMEOUT_S,
            check=False,
            stdin=subprocess.DEVNULL,
            creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ConfigError("La commande officielle de l'assistant n'a pas répondu.") from error


def _add_command(item: Assistant, cli: str, executable: Path) -> list[str]:
    options = {"claude-code": ["--transport", "stdio", "--scope", "user"], "grok": ["-s", "user"]}.get(item.key, [])
    return [cli, "mcp", "add", *options, SERVER_NAME, "--", str(executable), MCP_ARGUMENT]


def _remove_command(item: Assistant, cli: str) -> list[str]:
    scope = {"claude-code": ["--scope", "user"], "grok": ["-s", "user"]}.get(item.key, [])
    return [cli, "mcp", "remove", *scope, SERVER_NAME]


def _put_back(document: Document, names: list[str]) -> None:
    """Only our entries go back: the client may have written other things meanwhile."""
    current = mcp_config.read(document.path)
    changes = [
        Change(name, document.servers.get(name), mcp_config.toml_block(document.text, name) if document.toml else None)
        for name in names
        if current.servers.get(name) != document.servers.get(name)
    ]
    if changes:
        mcp_config.write(current, mcp_config.apply(current, changes))


def _undo(document: Document, ours: bytes, names: list[str]) -> None:
    """The exact previous file when it is still as we left it, else only our entries."""
    try:
        if mcp_config.read(document.path).raw != ours:
            _put_back(document, names)
        elif document.raw is None:
            document.path.unlink(missing_ok=True)
        else:
            document.path.write_bytes(document.raw)
    except (ConfigError, OSError):
        log.warning("assistant.undo_failed file=%s", document.path.name)


def _write_all(documents: list[Document], changes: Callable[[Document], list[Change]]) -> None:
    """Every file or none: what was already written is put back if a later one fails."""
    planned = [(document, changes(document)) for document in documents]
    texts = [(document, wanted, mcp_config.apply(document, wanted)) for document, wanted in planned]
    written: list[tuple[Document, bytes, list[str]]] = []
    try:
        for document, wanted, text in texts:
            if text != document.text:
                mcp_config.write(document, text)
                written.append((document, mcp_config.read(document.path).raw, [change.name for change in wanted]))
    except ConfigError:
        for document, ours, names in written:
            _undo(document, ours, names)
        raise


def connect(env: Environment, item: Assistant, executable: Path, backups: Backups, custom: str | None = None) -> bool:
    """Add or repair the ``reefkit`` entry. ``False`` when it was already right and nothing was written."""
    if not executable.is_file():
        raise ConfigError("ReefKit Tools est introuvable : réinstallez-le avant de connecter un assistant.")
    documents = [mcp_config.read(path) for path in targets(env, item, custom)]
    stale = [d for d in documents if not entry_ok(d.servers.get(SERVER_NAME), executable)]
    if not stale:
        return False
    folder = backups.create(item.key, documents, [SERVER_NAME])
    cli = _cli(env, item, custom)
    if cli:
        try:
            if documents[0].servers.get(SERVER_NAME) is not None:
                _run_cli(env, _remove_command(item, cli))
            done = _run_cli(env, _add_command(item, cli, executable))
            entry = mcp_config.read(documents[0].path).servers.get(SERVER_NAME)
            if done.returncode or not entry_ok(entry, executable):
                raise ConfigError("La commande officielle de l'assistant a échoué : rien n'est conservé.")
        except ConfigError:
            for document in documents:
                _put_back(document, [SERVER_NAME])
            raise
    else:
        _write_all(
            stale,
            lambda d: [Change(SERVER_NAME, _new_entry(item, d.servers.get(SERVER_NAME), executable))],
        )
    backups.seal(folder)
    log.info("assistant.connected key=%s", item.key)
    return True


def disconnect(env: Environment, item: Assistant, backups: Backups, custom: str | None = None) -> bool:
    """Remove the ``reefkit`` entry and nothing else."""
    documents = [mcp_config.read(path) for path in targets(env, item, custom)]
    holding = [d for d in documents if d.servers.get(SERVER_NAME) is not None]
    if not holding:
        return False
    folder = backups.create(item.key, documents, [SERVER_NAME])
    cli = _cli(env, item, custom)
    if cli:
        done = _run_cli(env, _remove_command(item, cli))
        if done.returncode or mcp_config.read(documents[0].path).servers.get(SERVER_NAME) is not None:
            for document in documents:
                _put_back(document, [SERVER_NAME])
            raise ConfigError("La commande officielle de l'assistant a échoué : rien n'est modifié.")
    else:
        _write_all(holding, lambda d: [Change(SERVER_NAME, None)])
    backups.seal(folder)
    log.info("assistant.disconnected key=%s", item.key)
    return True


def disable_duplicates(env: Environment, item: Assistant, backups: Backups, custom: str | None = None) -> int:
    """Switch off the individual servers ReefKit Tools replaces. Kept in the backup: « Restaurer » undoes it."""
    documents = [mcp_config.read(path) for path in targets(env, item, custom)]
    found = duplicates(item, documents)
    if not found:
        return 0
    extensions = [mcp_config.read(d.path) for d in found if d.extension]
    names = [d.name for d in found if not d.extension]
    switches = {str(extension.path): ["isEnabled"] for extension in extensions}
    folder = backups.create(item.key, [*documents, *extensions], names, switches)

    def changes(document: Document) -> list[Change]:
        result = []
        for name in names:
            entry = document.servers.get(name)
            if entry is None:
                continue
            # Some clients keep a switched-off server; for the others the entry leaves the file.
            off = {**entry, item.disabled[0]: item.disabled[1]} if item.disabled else None
            result.append(Change(name, off))
        return result

    _write_all(documents, changes)
    for extension in extensions:
        text = json.dumps({**extension.data, "isEnabled": False}, ensure_ascii=False, indent=2)
        mcp_config.write(extension, text)
    backups.seal(folder)
    return len(found)


@dataclass(frozen=True)
class Verification:
    state: State
    message: str


def verify(
    env: Environment,
    item: Assistant,
    executable: Path,
    backups: Backups,
    server_tools: Callable[[], int],
    custom: str | None = None,
) -> Verification:
    """Check what can really be checked: the entry, the server it starts and, when the client can tell, the
    connection itself. ``server_tools`` performs a real handshake and returns the number of functions."""
    status = inspect(env, item, executable, backups, custom)
    if status.state is not State.CONFIGURED:
        return Verification(status.state, status.problem or "ReefKit n'est pas encore configuré.")
    try:
        count = server_tools()
    except Exception as error:  # ToolsCliError: its message is made to be shown
        return Verification(State.WRONG, f"ReefKit Tools ne répond pas : {error}")
    cli = _cli(env, item, custom)
    # Only these two clients can tell whether they reach the server.
    if cli and item.key == "claude-code":
        done = _run_cli(env, [cli, "mcp", "get", SERVER_NAME])
        if done.returncode == 0 and "Connected" in done.stdout and "Failed" not in done.stdout:
            return Verification(State.VERIFIED, "Claude Code a établi la connexion avec ReefKit Tools.")
    elif cli and item.key == "grok" and _run_cli(env, [cli, "mcp", "doctor", SERVER_NAME]).returncode == 0:
        return Verification(State.VERIFIED, "Grok Build a établi la connexion avec ReefKit Tools.")
    return Verification(
        State.CONFIGURED,
        f"La configuration est correcte et ReefKit Tools répond ({count} fonctions). La connexion depuis "
        "l'assistant ne peut pas être vérifiée d'ici : envoyez-lui la phrase de vérification.",
    )


@dataclass(frozen=True)
class Outcome:
    key: str
    ok: bool
    message: str


def connect_many(
    env: Environment,
    keys: list[str],
    executable: Path,
    backups: Backups,
    custom: Mapping[str, str] | None = None,
    progress: Callable[[str], None] = lambda key: None,
) -> list[Outcome]:
    """Each assistant on its own: one failure neither stops nor undoes the others."""
    results = []
    for key in keys:
        progress(key)
        item = assistant(key)
        try:
            changed = connect(env, item, executable, backups, (custom or {}).get(key))
        except (ConfigError, OSError) as error:
            message = str(error) if isinstance(error, ConfigError) else "Accès refusé ou fichier indisponible."
            results.append(Outcome(key, False, message))
        else:
            results.append(Outcome(key, True, item.restart if changed else "Déjà configuré."))
    return results
