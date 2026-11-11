"""Developer access: test builds from GitHub repositories that the signed-in account can really read.

Nothing here runs for a public user: the network side only starts when a local ``developer.json`` lists
repositories (see docs/DEVELOPPEUR.md). Authentication is delegated to GitHub CLI (``gh``): the launcher
never sees, stores or logs a token, and never runs ``gh auth token``. Every permission is asked to GitHub,
per repository, when the developer view is refreshed and again right before a download: a badge or a
hidden button is never what protects a private release.

:class:`DevAccessProvider` is the seam for a later GitHub App implementation (OAuth device flow); the
catalogue, the configuration file and :class:`DeveloperAccess` do not depend on GitHub CLI.
"""

from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from reefkit_launcher.core import versions
from reefkit_launcher.core.catalog import ALLOWED_OWNERS
from reefkit_launcher.core.downloader import DownloadCancelled, IntegrityError, ensure_free_space
from reefkit_launcher.core.installer import Progress
from reefkit_launcher.core.resolver import parse_checksums_file

log = logging.getLogger(__name__)

CONFIG_VERSION = 1
CHANNELS = ("prerelease", "any")
HOST = "github.com"
CHUNK = 1024 * 1024
# How often a download checks the cancel flag while GitHub CLI is silent (slow or stalled network).
CANCEL_POLL_SECONDS = 0.2
CHECKSUMS_NAME = "SHA256SUMS.txt"
MAX_CHECKSUMS_SIZE = 1024 * 1024

_APP_ID = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")
_REPOSITORY = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")
_LOGIN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
# A glob on a file name only: no folder, ends with the Windows package type it selects.
_PATTERN = re.compile(r"^[A-Za-z0-9._ *?+-]{1,120}\.(exe|zip)$", re.IGNORECASE)
_ASSET_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ +-]{0,199}\.(exe|zip)$", re.IGNORECASE)
# vMAJOR.MINOR.PATCH with an optional pre-release suffix (v0.4.0-beta.1). The version doubles as a folder name.
_DEV_TAG = re.compile(r"^v((?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)(?:-[0-9A-Za-z]+(?:\.[0-9A-Za-z]+)*)?)$")
_SECRET_KEY = re.compile(r"token|secret|password|passwd|credential|authorization|bearer", re.IGNORECASE)
_SECRET_VALUE = re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")
_CONFIG_KEYS = {"repository", "channel", "asset_pattern"}

# Windows: never flash a console for background gh calls.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)


# --- errors (``user_message`` is French and never contains GitHub CLI output) -------------------------------


class DevAccessError(Exception):
    user_message = "Accès développeur indisponible."

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.user_message)
        if message:
            self.user_message = message


class ConfigError(DevAccessError):
    user_message = "developer.json est invalide."


class CliMissing(DevAccessError):
    user_message = "GitHub CLI (gh) n'est pas installé."


class NotSignedIn(DevAccessError):
    user_message = "Aucune session GitHub : connectez GitHub CLI."


class SessionExpired(DevAccessError):
    user_message = "La session GitHub a expiré ou a été révoquée : reconnectez GitHub CLI."


class AccessDenied(DevAccessError):
    user_message = "Ce compte GitHub n'a pas accès aux versions de test de cette application."


class NoTestRelease(DevAccessError):
    user_message = "Aucune version de test publiée pour le moment."


class NoInstallableAsset(DevAccessError):
    user_message = "La version de test ne contient pas de fichier Windows installable."


class DevNetworkError(DevAccessError):
    user_message = "GitHub est injoignable. Réessayez plus tard."


class DevDownloadError(DevAccessError):
    user_message = "Téléchargement de la version de test interrompu."


# --- local configuration ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class PrivateApp:
    """Where the test builds of one catalogue application live (developer.json, never the catalogue)."""

    app_id: str
    repository: str
    channel: str = "prerelease"
    asset_pattern: str = "*-setup.exe"


def _find_secrets(value: Any, path: str = "") -> list[str]:
    found = []
    if isinstance(value, dict):
        for key, item in value.items():
            where = f"{path}.{key}" if path else str(key)
            if _SECRET_KEY.search(str(key)):
                found.append(where)
            found.extend(_find_secrets(item, where))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(_find_secrets(item, f"{path}[{index}]"))
    elif isinstance(value, str) and _SECRET_VALUE.search(value):
        found.append(path)
    return found


def parse_config(data: Any) -> dict[str, PrivateApp]:
    """Validate a decoded developer.json. Raises :class:`ConfigError` listing every problem."""
    if not isinstance(data, dict):
        raise ConfigError("developer.json : objet JSON attendu.")
    secrets = _find_secrets(data)
    if secrets:
        # The location only, never the value: the file must not hold credentials at all.
        raise ConfigError(f"developer.json ne doit contenir aucun jeton ni secret ({', '.join(secrets)}).")
    problems = []
    if data.get("version", CONFIG_VERSION) != CONFIG_VERSION:
        problems.append(f"version {data.get('version')!r} non prise en charge")
    unknown = set(data) - {"version", "private_apps", "$comment"}
    if unknown:
        problems.append(f"champs inconnus : {', '.join(sorted(unknown))}")
    raw_apps = data.get("private_apps", {})
    if not isinstance(raw_apps, dict):
        problems.append("private_apps : objet attendu")
        raw_apps = {}
    apps = {}
    for app_id, entry in raw_apps.items():
        where = f"private_apps.{app_id}"
        if not _APP_ID.match(str(app_id)):
            problems.append(f"{where} : identifiant du catalogue attendu")
            continue
        if not isinstance(entry, dict):
            problems.append(f"{where} : objet attendu")
            continue
        extra = set(entry) - _CONFIG_KEYS - {"$comment"}
        if extra:
            problems.append(f"{where} : champs inconnus : {', '.join(sorted(extra))}")
        repository = entry.get("repository")
        if not isinstance(repository, str) or not _REPOSITORY.match(repository):
            problems.append(f"{where}.repository : PROPRIÉTAIRE/DÉPÔT attendu")
            continue
        if repository.upper().startswith("OWNER/"):
            problems.append(f"{where}.repository : remplacez l'exemple OWNER/… par le vrai dépôt")
            continue
        if repository.split("/")[0] not in ALLOWED_OWNERS:
            # Same rule as public downloads: only the suite's own GitHub accounts.
            problems.append(f"{where}.repository : propriétaire non autorisé ({', '.join(sorted(ALLOWED_OWNERS))})")
            continue
        channel = entry.get("channel", "prerelease")
        if channel not in CHANNELS:
            problems.append(f"{where}.channel : {' ou '.join(CHANNELS)}")
            continue
        pattern = entry.get("asset_pattern", "*-setup.exe")
        if not isinstance(pattern, str) or not _PATTERN.match(pattern):
            problems.append(f"{where}.asset_pattern : motif de nom de fichier .exe ou .zip, sans dossier")
            continue
        apps[str(app_id)] = PrivateApp(str(app_id), repository, channel, pattern)
    if problems:
        raise ConfigError("developer.json : " + " ; ".join(problems))
    return apps


def load_config(path: Path) -> dict[str, PrivateApp]:
    """The developer configuration, or ``{}`` when the optional file does not exist."""
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ConfigError(f"developer.json illisible ({type(error).__name__}).") from error
    return parse_config(data)


# --- releases ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class DevAsset:
    id: int
    name: str
    size: int
    sha256: str | None

    @property
    def kind(self) -> str:
        """``portable`` for a ZIP archive, ``installer`` for an Inno Setup executable."""
        return "installer" if self.name.lower().endswith(".exe") else "portable"


@dataclass(frozen=True)
class DevRelease:
    tag: str
    version: str
    name: str
    body: str
    published_at: str
    html_url: str
    prerelease: bool
    asset: DevAsset
    checksums: DevAsset | None = None


def dev_version_from_tag(tag: str) -> str | None:
    """``v0.4.0-beta.1`` -> ``0.4.0-beta.1``; anything else (or not PEP 440 comparable) -> ``None``."""
    match = _DEV_TAG.match(tag)
    if not match or versions.parse(match.group(1)) is None:
        return None
    return match.group(1)


def _asset(raw: Any) -> DevAsset | None:
    if not isinstance(raw, dict):
        return None
    try:
        asset_id, size, name = int(raw["id"]), int(raw.get("size") or 0), str(raw["name"])
    except (KeyError, TypeError, ValueError):
        return None
    digest = raw.get("digest")
    sha256 = digest[7:].lower() if isinstance(digest, str) and re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest) else None
    return DevAsset(asset_id, name, size, sha256)


def select_release(data: Any, config: PrivateApp) -> DevRelease:
    """Newest usable test release of a ``/releases`` list and its single Windows package.

    Drafts are never used. With the ``prerelease`` channel only pre-releases count; with ``any``, stable
    releases too. Exactly one asset must match ``asset_pattern``: GitHub's automatic source archives are
    not assets, and a ZIP that does not contain the catalogue's executable is refused at extraction.
    """
    if not isinstance(data, list):
        raise DevAccessError("Réponse de GitHub inattendue.")
    candidates = []
    for item in data:
        if not isinstance(item, dict) or item.get("draft"):
            continue
        prerelease = bool(item.get("prerelease"))
        if config.channel == "prerelease" and not prerelease:
            continue
        version = dev_version_from_tag(str(item.get("tag_name", "")))
        if version is None:
            continue
        candidates.append((versions.parse(version), version, item))
    if not candidates:
        raise NoTestRelease()
    _, version, item = max(candidates, key=lambda candidate: candidate[0])
    assets = [asset for asset in (_asset(raw) for raw in item.get("assets") or []) if asset is not None]
    pattern = config.asset_pattern.lower()
    matching = [a for a in assets if _ASSET_NAME.match(a.name) and fnmatch.fnmatchcase(a.name.lower(), pattern)]
    if not matching:
        raise NoInstallableAsset(
            f"La version de test {version} ne contient aucun fichier Windows correspondant à "
            f"« {config.asset_pattern} » (les archives du code source ne sont jamais installées)."
        )
    if len(matching) > 1:
        raise NoInstallableAsset(
            f"Plusieurs fichiers de la version de test {version} correspondent à « {config.asset_pattern} » : "
            "précisez asset_pattern dans developer.json."
        )
    if matching[0].size <= 0:
        raise NoInstallableAsset(f"Le fichier {matching[0].name} est vide.")
    checksums = next((asset for asset in assets if asset.name == CHECKSUMS_NAME), None)
    if matching[0].sha256 is None and checksums is None:
        raise NoInstallableAsset(
            f"La version de test {version} ne fournit aucune empreinte SHA-256 (ni empreinte GitHub, ni "
            f"{CHECKSUMS_NAME}) : installation refusée."
        )
    tag = str(item["tag_name"])
    return DevRelease(
        tag=tag,
        version=version,
        name=str(item.get("name") or tag),
        body=str(item.get("body") or ""),
        published_at=str(item.get("published_at") or ""),
        html_url=str(item.get("html_url") or ""),
        prerelease=bool(item.get("prerelease")),
        asset=matching[0],
        checksums=checksums,
    )


# --- session and provider ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Session:
    state: str  # missing | signed-out | expired | signed-in | error
    login: str | None = None
    message: str = ""

    @property
    def signed_in(self) -> bool:
        return self.state == "signed-in"


ProgressFn = Callable[[int, int], None]


class DevAccessProvider(Protocol):
    """How the launcher talks to GitHub as the developer. GitHub CLI today, a GitHub App later."""

    def available(self) -> bool: ...

    def session(self) -> Session: ...

    def check_access(self, repository: str) -> None: ...

    def list_releases(self, repository: str) -> Any: ...

    def download_asset(
        self, repository: str, asset: DevAsset, destination: Path, progress: ProgressFn, cancelled: Callable[[], bool]
    ) -> None: ...

    def start_login(self) -> bool: ...


def _gh_candidates(environ: dict[str, str]) -> list[Path]:
    places = []
    for variable in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        if environ.get(variable):
            places.append(Path(environ[variable]) / "GitHub CLI" / "gh.exe")
    if environ.get("LOCALAPPDATA"):
        places.append(Path(environ["LOCALAPPDATA"]) / "Programs" / "GitHub CLI" / "gh.exe")
    return places


class GhCliProvider:
    """GitHub CLI behind a strict whitelist of commands: ``auth status``, ``auth login`` and ``api``.

    Commands are argument lists (never a shell); the repository and asset id are validated before they
    reach a command line; GitHub CLI's own output is never shown nor logged, only classified.
    """

    FORBIDDEN = (("auth", "token"), ("auth", "refresh"), ("auth", "logout"))

    def __init__(
        self,
        executable: Path | None = None,
        run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
        popen: Callable[..., Any] = subprocess.Popen,
        which: Callable[[str], str | None] = shutil.which,
        environ: dict[str, str] | None = None,
        timeout: float = 30,
    ) -> None:
        self._executable = executable
        self._run_fn = run
        self._popen = popen
        self._which = which
        self._environ = dict(os.environ if environ is None else environ)
        self.timeout = timeout

    def executable(self) -> Path | None:
        if self._executable is not None:
            return self._executable
        found = self._which("gh")
        if found:
            return Path(found)
        return next((path for path in _gh_candidates(self._environ) if path.is_file()), None)

    def available(self) -> bool:
        return self.executable() is not None

    def _env(self) -> dict[str, str]:
        env = dict(self._environ)
        env.update({"GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "NO_COLOR": "1", "GH_PAGER": ""})
        env.pop("GH_DEBUG", None)  # debug output could include request headers
        return env

    def command(self, *args: str) -> list[str]:
        if any(tuple(args[: len(forbidden)]) == forbidden for forbidden in self.FORBIDDEN):
            raise DevAccessError("Commande GitHub CLI interdite.")
        if not args or args[0] not in ("auth", "api"):
            raise DevAccessError("Commande GitHub CLI interdite.")
        executable = self.executable()
        if executable is None:
            raise CliMissing()
        return [str(executable), *args]

    def _run(self, *args: str) -> subprocess.CompletedProcess:
        command = self.command(*args)
        try:
            return self._run_fn(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout,
                check=False,
                env=self._env(),
                stdin=subprocess.DEVNULL,
                creationflags=NO_WINDOW,
            )
        except FileNotFoundError as error:
            raise CliMissing() from error
        except subprocess.TimeoutExpired as error:
            raise DevNetworkError() from error
        except OSError as error:
            raise DevAccessError("GitHub CLI n'a pas pu être lancé.") from error

    @staticmethod
    def classify(stderr: str) -> DevAccessError:
        """Map GitHub CLI's error text to a safe, generic error. The text itself is never kept."""
        text = (stderr or "").lower()
        if "http 401" in text or "bad credentials" in text or ("token" in text and "invalid" in text):
            return SessionExpired()
        if "not logged" in text or "gh auth login" in text or "authentication required" in text:
            return NotSignedIn()
        if "http 404" in text or "http 403" in text or "not found" in text:
            return AccessDenied()
        if any(word in text for word in ("could not resolve", "no such host", "timeout", "connection", "network")):
            return DevNetworkError()
        return DevAccessError("GitHub CLI a renvoyé une erreur.")

    def session(self) -> Session:
        if self.executable() is None:
            return Session("missing", message=CliMissing.user_message)
        try:
            status = self._run("auth", "status", "--hostname", HOST)
            if status.returncode != 0:
                error = self.classify(status.stderr + status.stdout)
                if isinstance(error, SessionExpired):
                    return Session("expired", message=error.user_message)
                if isinstance(error, DevNetworkError):
                    return Session("error", message=error.user_message)
                return Session("signed-out", message=NotSignedIn.user_message)
            user = self._run("api", "user", "--jq", ".login")
        except DevAccessError as error:
            state = "missing" if isinstance(error, CliMissing) else "error"
            return Session(state, message=error.user_message)
        if user.returncode != 0:
            error = self.classify(user.stderr)
            if isinstance(error, SessionExpired | NotSignedIn):
                return Session("expired", message=SessionExpired.user_message)
            return Session("error", message=error.user_message)
        login = user.stdout.strip()
        if not _LOGIN.match(login):
            return Session("error", message="Réponse de GitHub inattendue.")
        return Session("signed-in", login)

    def check_access(self, repository: str) -> None:
        """Ask GitHub whether the signed-in account can read ``repository`` (``permissions.pull``)."""
        if not _REPOSITORY.match(repository):
            raise AccessDenied()
        result = self._run("api", f"repos/{repository}", "--jq", ".permissions.pull")
        if result.returncode != 0:
            raise self.classify(result.stderr)
        if result.stdout.strip() != "true":
            raise AccessDenied()

    def list_releases(self, repository: str) -> Any:
        if not _REPOSITORY.match(repository):
            raise AccessDenied()
        result = self._run("api", f"repos/{repository}/releases?per_page=30")
        if result.returncode != 0:
            raise self.classify(result.stderr)
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError as error:
            raise DevAccessError("Réponse de GitHub inattendue.") from error

    def download_asset(
        self,
        repository: str,
        asset: DevAsset,
        destination: Path,
        progress: ProgressFn,
        cancelled: Callable[[], bool],
    ) -> None:
        """Stream a release asset through ``gh api`` into ``destination`` (via ``.part``), with progress."""
        if not _REPOSITORY.match(repository) or asset.id <= 0:
            raise AccessDenied()
        command = self.command(
            "api", f"repos/{repository}/releases/assets/{asset.id}", "-H", "Accept: application/octet-stream"
        )
        part = destination.with_name(destination.name + ".part")
        done = 0
        with tempfile.TemporaryFile() as errors:
            try:
                process = self._popen(
                    command,
                    stdout=subprocess.PIPE,
                    stderr=errors,
                    stdin=subprocess.DEVNULL,
                    env=self._env(),
                    creationflags=NO_WINDOW,
                )
            except OSError as error:
                raise CliMissing() from error
            # Reading the pipe blocks while gh is silent: a watcher kills gh as soon as the user cancels (or the
            # launcher quits), which ends the read with EOF instead of leaving the worker and gh.exe running.
            finished = threading.Event()
            watcher = threading.Thread(
                target=_kill_on_cancel, args=(process, cancelled, finished), name="gh-download-cancel", daemon=True
            )
            watcher.start()
            # read1() returns whatever is available instead of waiting for a full chunk.
            read = getattr(process.stdout, "read1", None) or process.stdout.read
            try:
                with part.open("wb") as handle:
                    while True:
                        if cancelled():
                            raise DownloadCancelled("Installation annulée.")
                        chunk = read(CHUNK)
                        if not chunk:
                            if cancelled():  # EOF caused by the watcher killing gh
                                raise DownloadCancelled("Installation annulée.")
                            break
                        done += len(chunk)
                        if done > asset.size:
                            raise IntegrityError(f"{asset.name} dépasse la taille annoncée par GitHub.")
                        handle.write(chunk)
                        progress(done, asset.size)
                code = process.wait(timeout=self.timeout)
                if code != 0:
                    errors.seek(0)
                    raise self.classify(errors.read().decode("utf-8", errors="replace"))
                if done != asset.size:
                    raise DevDownloadError(
                        f"Téléchargement incomplet de {asset.name} ({done} octets sur {asset.size})."
                    )
                part.replace(destination)
            except BaseException:
                if process.poll() is None:
                    process.kill()
                process.wait()
                part.unlink(missing_ok=True)
                raise
            finally:
                finished.set()
                watcher.join(timeout=2)
                if process.stdout is not None:
                    process.stdout.close()

    def start_login(self) -> bool:
        """Open ``gh auth login`` in its own console window: the developer completes it in the browser."""
        try:
            command = self.command("auth", "login", "--hostname", HOST, "--git-protocol", "https", "--web")
        except CliMissing:
            return False
        env = self._env()
        env.pop("GH_PROMPT_DISABLED", None)  # this one is interactive on purpose
        self._popen(command, env=env, creationflags=NEW_CONSOLE)
        log.info("developer.login_started")
        return True


# --- orchestration (no Qt: runs in worker threads) ---------------------------------------------------------


@dataclass(frozen=True)
class DevAppState:
    app_id: str
    access: str  # granted | denied | unknown | error
    release: DevRelease | None = None
    problem: str | None = None

    @property
    def granted(self) -> bool:
        return self.access == "granted"


@dataclass(frozen=True)
class DevSnapshot:
    configured: bool
    session: Session | None = None
    apps: dict[str, DevAppState] = field(default_factory=dict)
    config_error: str | None = None

    def granted(self, app_id: str) -> DevAppState | None:
        state = self.apps.get(app_id)
        return state if state is not None and state.granted and self.session and self.session.signed_in else None


class DeveloperAccess:
    def __init__(self, provider: DevAccessProvider, config_path: Path, downloads: Path) -> None:
        self.provider = provider
        self.config_path = config_path
        self.downloads = downloads

    def configured(self) -> bool:
        return self.config_path.is_file()

    def refresh(self, catalogue_ids: Iterable[str]) -> DevSnapshot:
        """Session, then per configured application: permission, newest test release, installable file."""
        try:
            config = load_config(self.config_path)
        except ConfigError as error:
            return DevSnapshot(True, None, {}, error.user_message)
        session = self.provider.session()
        if not config:
            return DevSnapshot(self.configured(), session)
        known = set(catalogue_ids)
        apps = {app_id: DevAppState(app_id, "unknown") for app_id in config if app_id in known}
        if not session.signed_in:
            return DevSnapshot(True, session, apps)
        for app_id in list(apps):
            try:
                release = self._fetch(config[app_id])
            except AccessDenied:
                apps[app_id] = DevAppState(app_id, "denied", problem=AccessDenied.user_message)
            except (NoTestRelease, NoInstallableAsset) as error:
                apps[app_id] = DevAppState(app_id, "granted", problem=error.user_message)
            except (SessionExpired, NotSignedIn) as error:
                return DevSnapshot(True, Session("expired", message=error.user_message), {})
            except DevAccessError as error:
                apps[app_id] = DevAppState(app_id, "error", problem=error.user_message)
            else:
                apps[app_id] = DevAppState(app_id, "granted", release)
        log.info(
            "developer.refreshed apps=%d granted=%d",
            len(apps),
            sum(1 for state in apps.values() if state.granted),
        )
        return DevSnapshot(True, session, apps)

    def _fetch(self, config: PrivateApp) -> DevRelease:
        self.provider.check_access(config.repository)
        return select_release(self.provider.list_releases(config.repository), config)

    def prepare(self, app_id: str) -> tuple[PrivateApp, DevRelease]:
        """Re-check everything right before a download: configuration, session, permission, release."""
        config = load_config(self.config_path).get(app_id)
        if config is None:
            raise AccessDenied()
        session = self.provider.session()
        if not session.signed_in:
            raise SessionExpired() if session.state == "expired" else NotSignedIn(session.message or None)
        return config, self._fetch(config)

    def fetcher(self, config: PrivateApp, release: DevRelease) -> Callable[..., Path]:
        """A :data:`installer.PackageFetcher` downloading ``release.asset`` through the provider, verified."""

        def fetch(asset, progress, cancelled) -> Path:
            if asset.name != release.asset.name:
                raise DevDownloadError("Fichier inattendu.")
            progress(Progress("verify"))
            expected = self._expected_sha256(config, release, cancelled)
            destination = self._destination(release.asset.name)
            ensure_free_space(self.downloads, release.asset.size * 2)
            self.provider.download_asset(
                config.repository,
                release.asset,
                destination,
                lambda done, total: progress(Progress("download", done, total)),
                cancelled,
            )
            progress(Progress("verify"))
            if expected is not None and _sha256(destination) != expected:
                destination.unlink(missing_ok=True)
                raise IntegrityError(f"{release.asset.name} ne correspond pas à son empreinte SHA-256.")
            log.info(
                "developer.downloaded app=%s version=%s verified=%s", config.app_id, release.version, bool(expected)
            )
            return destination

        return fetch

    def _destination(self, name: str) -> Path:
        if not _ASSET_NAME.match(name):
            raise DevDownloadError("Nom de fichier refusé.")
        self.downloads.mkdir(parents=True, exist_ok=True)
        destination = (self.downloads / name).resolve()
        if destination.parent != self.downloads.resolve():
            raise DevDownloadError("Nom de fichier refusé.")
        return destination

    def _expected_sha256(self, config: PrivateApp, release: DevRelease, cancelled: Callable[[], bool]) -> str:
        """Every available hash source must agree (GitHub's digest, SHA256SUMS.txt); at least one is required."""
        sources = {}
        if release.asset.sha256:
            sources["GitHub"] = release.asset.sha256
        sums_asset = release.checksums
        if sums_asset is not None:
            if sums_asset.size > MAX_CHECKSUMS_SIZE:
                raise IntegrityError(f"{CHECKSUMS_NAME} anormalement volumineux.")
            with tempfile.TemporaryDirectory(prefix="reefkit-sums-") as folder:
                target = Path(folder) / CHECKSUMS_NAME
                self.provider.download_asset(config.repository, sums_asset, target, lambda d, t: None, cancelled)
                if sums_asset.sha256 and _sha256(target) != sums_asset.sha256:
                    raise IntegrityError(f"{CHECKSUMS_NAME} ne correspond pas à son empreinte GitHub.")
                sums = parse_checksums_file(target.read_text(encoding="utf-8", errors="replace"))
            if release.asset.name in sums:
                sources[CHECKSUMS_NAME] = sums[release.asset.name]
        if len(set(sources.values())) > 1:
            raise IntegrityError(f"Empreintes contradictoires ({', '.join(sources)}) : installation refusée.")
        if not sources:
            raise IntegrityError("Aucune empreinte SHA-256 de confiance : installation refusée.")
        return next(iter(sources.values()))


def _kill_on_cancel(process: Any, cancelled: Callable[[], bool], finished: threading.Event) -> None:
    """Kill ``process`` once ``cancelled()`` turns true; stop watching when ``finished`` is set."""
    while not finished.wait(CANCEL_POLL_SECONDS):
        if cancelled():
            if process.poll() is None:
                with contextlib.suppress(OSError):  # already gone
                    process.kill()
            return


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()
