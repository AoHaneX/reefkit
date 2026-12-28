"""Catalogue model and validation (the bundled, cached and remote copies are chosen by ``remote_catalog``).

The authoring rules live in ``validate_catalog.py`` at the repository root; this module re-checks what
the launcher depends on for safety (repositories, file names, executable paths) before trusting a
catalogue, because a remote copy could be tampered with.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from reefkit_launcher.core import versions

log = logging.getLogger(__name__)

SUPPORTED_CATALOG_VERSION = 1
SUPPORTED_CONVENTION = 1
# Downloads are only ever taken from repositories owned by these GitHub accounts.
ALLOWED_OWNERS = frozenset({"AoHaneX"})

_ID = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$")
_REPOSITORY = re.compile(r"^([A-Za-z0-9-]+)/(?!\.\.?$)([A-Za-z0-9._-]+)$")
# Only the switches of a silent per-user Inno Setup install: a catalogue can never pass anything else.
SILENT_ARGUMENTS = frozenset({"/VERYSILENT", "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER", "/SP-"})
UNINSTALL_ROOT = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
_FILE_PATTERN = re.compile(r"^[A-Za-z0-9._ -]*\{version\}[A-Za-z0-9._ -]*$")
_ICON = re.compile(r"^[a-z0-9-]+\.png$")
# The only shape of a portfolio page: one lower-case file name, so a catalogue can never choose another
# domain, protocol, folder, query or fragment.
_PORTFOLIO_PAGE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*\.html$")
# The one place that knows the portfolio's address: change it here (and nowhere else) to move the site.
PORTFOLIO_BASE_URL = "https://blue-shrimp.rainbowaohane.workers.dev/"
LAUNCHER_PORTFOLIO_PAGE = "reefkit.html"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
MAX_ICON_BYTES = 512 * 1024  # a mascot is a 256 px PNG of a few tens of kilobytes
_GUID = re.compile(r"^\{[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}\}$")
INSTALL_TYPES = ("portable", "installer")
SUPPORTED_CHANNELS = ("latest",)
INTEGRITY_MODES = ("checksums-file", "release-notes", "none")
# What a published application must describe: where its releases are and how to install them. An
# application that is only planned or in development may omit the whole block, never part of it.
PUBLICATION_KEYS = (
    "distribution",
    "availableVersion",
    "platform",
    "tag",
    "assets",
    "executable",
    "install",
    "userData",
    "requirements",
    "compatibility",
)


class AppStatus(Enum):
    """Public lifecycle of an application, set by the catalogue only (never by a repository's visibility)."""

    AVAILABLE = "available"
    IN_DEVELOPMENT = "in-development"
    PLANNED = "planned"

    @property
    def label(self) -> str:
        return {"available": "Disponible", "in-development": "En développement", "planned": "À venir"}[self.value]


class AppKind(Enum):
    """What an entry is: a windowed application, or a GUI-less tool (CLI / MCP server) that is only installed."""

    APP = "app"
    TOOL = "tool"


class CatalogError(ValueError):
    """The catalogue is unusable; the message lists every problem."""


def safe_relative_exe(path: object) -> bool:
    """A forward-slash relative path to a ``.exe`` that cannot leave its folder."""
    if not isinstance(path, str) or not path.lower().endswith(".exe"):
        return False
    if path.startswith("/") or "\\" in path or ":" in path:
        return False
    return all(part not in ("", ".", "..") for part in path.split("/"))


@dataclass(frozen=True)
class InstallerInfo:
    technology: str
    app_id: str
    silent_arguments: tuple[str, ...]
    uninstall_key: str
    default_directory: str | None


@dataclass(frozen=True)
class AssetNames:
    portable: str
    installer: str | None
    checksums: str | None

    def format(self, version: str) -> AssetNames:
        def fill(value: str | None) -> str | None:
            return value.replace("{version}", version) if value else value

        return AssetNames(fill(self.portable) or "", fill(self.installer), fill(self.checksums))


@dataclass(frozen=True)
class LegacyRule:
    min_version: str
    max_version: str
    assets: AssetNames
    executable_relative_path: str
    integrity: str
    note: str = ""

    def covers(self, version: str) -> bool:
        low, high, value = versions.parse(self.min_version), versions.parse(self.max_version), versions.parse(version)
        return None not in (low, high, value) and low <= value <= high  # type: ignore[operator]


MAX_FEATURES = 8
MAX_FEATURE_LENGTH = 160
MAX_NEWS_LENGTH = 80  # the editorial note behind the blue dot


def portfolio_url(page: object) -> str:
    """The address of a portfolio page, ``""`` for anything but a plain ``name.html`` file name."""
    if not (isinstance(page, str) and _PORTFOLIO_PAGE.fullmatch(page)):
        return ""
    return PORTFOLIO_BASE_URL + page


@dataclass(frozen=True)
class UserDataLocation:
    path: str
    content: str


@dataclass(frozen=True)
class AppEntry:
    id: str
    display_name: str
    description: str
    status: AppStatus = AppStatus.AVAILABLE
    development_builds: bool = False
    icon: str | None = None
    kind: AppKind = AppKind.APP
    # File name of the application's page on the portfolio ("octotap.html"); empty when it has none yet.
    portfolio_page: str = ""
    # What the application can do, one short sentence each (the « ? » bubble next to its status).
    features: tuple[str, ...] = ()
    # Optional editorial note (« Nouveau : … »): a change of its text shows the blue dot again until the page is opened.
    news: str = ""
    # Ids of the applications a tool works with (tools only; shown on its page, never used to install anything).
    compatible_apps: tuple[str, ...] = ()
    # Publication block: empty defaults when the catalogue does not describe it (see ``published``).
    repository: str = ""
    channel: str = "latest"
    available_version: str | None = None
    tag_pattern: str = "v{version}"
    assets: AssetNames = AssetNames("", None, None)
    executable_name: str = ""
    executable_relative_path: str = ""
    install_types: tuple[str, ...] = ()
    preferred_install: str = ""
    installer: InstallerInfo | None = None
    user_data: tuple[UserDataLocation, ...] = ()
    legacy: tuple[LegacyRule, ...] = ()
    first_convention_version: str = "0.0.0"

    @property
    def is_tool(self) -> bool:
        """No window to open: installed, updated and removed like any portable app, but never launched."""
        return self.kind is AppKind.TOOL

    @property
    def published(self) -> bool:
        """The catalogue describes a repository, its files and how to install them."""
        return bool(self.repository and self.executable_name and self.install_types)

    @property
    def public_downloads(self) -> bool:
        """Only an available application is ever downloaded through the public channel."""
        return self.status is AppStatus.AVAILABLE and self.published

    @property
    def repository_url(self) -> str:
        return f"https://github.com/{self.repository}"

    @property
    def portfolio_url(self) -> str:
        """The application's page on the portfolio, or ``""`` when the catalogue gives none."""
        return portfolio_url(self.portfolio_page)


@dataclass(frozen=True)
class IconSpec:
    sha256: str
    size: int


@dataclass(frozen=True)
class Catalog:
    catalog_version: int
    updated: str
    publisher: str
    applications: tuple[AppEntry, ...]
    source: str = "bundled"
    raw: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)
    revision: int = 0  # raised by every publication of the official catalogue: orders copies of the same day
    minimum_launcher: str = ""  # launchers older than this keep the catalogue they already have
    icons: dict[str, IconSpec] = field(default_factory=dict, compare=False)  # remote mascots: name -> hash and size

    @property
    def visible(self) -> tuple[AppEntry, ...]:
        """Applications shown in the library: every status (available, in development, planned)."""
        return self.applications

    def get(self, app_id: str) -> AppEntry | None:
        return next((app for app in self.applications if app.id == app_id), None)

    @property
    def order(self) -> tuple[str, int]:
        return self.updated, self.revision

    def is_newer_than(self, other: Catalog) -> bool:
        return self.order > other.order


def _require(data: dict, keys: Iterable[str], where: str, problems: list[str]) -> bool:
    missing = [key for key in keys if key not in data]
    if missing:
        problems.append(f"{where}: champs manquants : {', '.join(missing)}")
    return not missing


def _parse_assets(data: Any, where: str, problems: list[str], *, convention: bool) -> AssetNames | None:
    if not isinstance(data, dict) or not _require(data, ("portable", "installer", "checksums"), where, problems):
        return None
    portable, installer, checksums = data["portable"], data["installer"], data["checksums"]
    for key, value in (("portable", portable), ("installer", installer)):
        if value is None and key == "installer":
            continue
        if not isinstance(value, str) or not _FILE_PATTERN.match(value):
            problems.append(f"{where}.{key} : nom de fichier contenant {{version}}, sans dossier")
    if convention:
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]*-v\{version\}-win64\.zip", str(portable)):
            problems.append(f"{where}.portable : <AppName>-v{{version}}-win64.zip attendu")
        if checksums != "SHA256SUMS.txt":
            problems.append(f"{where}.checksums : SHA256SUMS.txt attendu")
    elif checksums is not None and (not isinstance(checksums, str) or "/" in checksums or "\\" in checksums):
        problems.append(f"{where}.checksums : nom de fichier attendu")
    return AssetNames(str(portable), installer, checksums)


def _parse_app(data: Any, problems: list[str]) -> AppEntry | None:
    if not isinstance(data, dict):
        problems.append("applications : objets attendus")
        return None
    where = f"applications[{data.get('id', '?')}]"
    if not _require(data, ("id", "displayName", "status"), where, problems):
        return None
    count = len(problems)

    app_id = data["id"]
    if not isinstance(app_id, str) or not _ID.match(app_id):
        problems.append(f"{where}.id : minuscules, chiffres et tirets")
    try:
        status = AppStatus(data["status"])
    except ValueError:
        problems.append(f"{where}.status : available, in-development ou planned")
        status = AppStatus.PLANNED
    development_builds = data.get("developmentBuilds", False)
    if not isinstance(development_builds, bool):
        problems.append(f"{where}.developmentBuilds : booléen attendu")
    icon = data.get("icon")
    if icon is not None and not (isinstance(icon, str) and _ICON.match(icon)):
        problems.append(f"{where}.icon : nom de fichier .png en minuscules")
    try:
        kind = AppKind(data.get("kind", "app"))
    except ValueError:
        problems.append(f"{where}.kind : app ou tool")
        kind = AppKind.APP
    # Lenient on purpose (unlike validate_catalog.py): an unusable link only hides the menu entry, it never
    # makes the whole catalogue, and so the applications, unavailable.
    portfolio_page = data.get("portfolioPage", "")
    if portfolio_page and not portfolio_url(portfolio_page):
        log.warning("%s.portfolioPage ignorée : nom de fichier .html en minuscules attendu", where)
        portfolio_page = ""
    features = data.get("features", [])
    if not isinstance(features, list) or not all(isinstance(item, str) and item for item in features):
        log.warning("%s.features ignorée : liste de phrases attendue", where)
        features = []
    news = data.get("news", "")
    if not isinstance(news, str) or len(news.strip()) > MAX_NEWS_LENGTH:
        log.warning("%s.news ignorée : une phrase de %d caractères au plus attendue", where, MAX_NEWS_LENGTH)
        news = ""
    compatible = data.get("compatibleApps", [])
    if not isinstance(compatible, list) or not all(isinstance(item, str) and _ID.match(item) for item in compatible):
        problems.append(f"{where}.compatibleApps : liste d'identifiants d'applications")
        compatible = []
    elif compatible and kind is not AppKind.TOOL:
        problems.append(f"{where}.compatibleApps : réservé aux entrées de type tool")
    identity: dict[str, Any] = {
        "id": app_id,
        "display_name": str(data["displayName"]),
        "description": str(data.get("description", "")),
        "status": status,
        "development_builds": development_builds is True,
        "icon": icon,
        "kind": kind,
        "portfolio_page": portfolio_page,
        "features": tuple(item[:MAX_FEATURE_LENGTH] for item in features[:MAX_FEATURES]),
        "news": news.strip(),
        "compatible_apps": tuple(compatible),
    }

    present = [key for key in PUBLICATION_KEYS if key in data]
    publication: dict[str, Any] | None = {}
    if status is AppStatus.AVAILABLE or present:
        if not _require(data, PUBLICATION_KEYS, where, problems):
            return None
        publication = _parse_publication(data, status, where, problems)
    if len(problems) != count or publication is None:
        return None
    return AppEntry(**identity, **publication)


def _parse_publication(data: dict, status: AppStatus, where: str, problems: list[str]) -> dict[str, Any] | None:
    """Repository, files and installation of an application; ``None`` when they are unusable."""
    count = len(problems)
    distribution = data["distribution"] if isinstance(data["distribution"], dict) else {}
    if distribution.get("provider") != "github-releases":
        problems.append(f"{where}.distribution.provider : github-releases attendu")
    repository = str(distribution.get("repository", ""))
    match = _REPOSITORY.match(repository)
    if not match:
        problems.append(f"{where}.distribution.repository : propriétaire/dépôt attendu")
    elif match.group(1) not in ALLOWED_OWNERS:
        problems.append(f"{where}.distribution.repository : propriétaire {match.group(1)!r} non autorisé")
    if "public" in distribution or "privateReason" in distribution:
        problems.append(f"{where}.distribution.public : remplacé par status (available, in-development, planned)")
    channel = distribution.get("channel", "latest")
    # Same rule as catalog.schema.json: "beta" is prepared in GitHubClient but not open in V1, so a remote
    # catalogue cannot switch an application to prereleases.
    if channel not in SUPPORTED_CHANNELS:
        problems.append(f"{where}.distribution.channel : latest attendu")

    available = data["availableVersion"]
    if available is not None and not (isinstance(available, str) and versions.is_strict(available)):
        problems.append(f"{where}.availableVersion : MAJOR.MINOR.PATCH ou null")
    if status is AppStatus.AVAILABLE and available is None:
        problems.append(f"{where}.availableVersion : obligatoire pour une application disponible")
    if status is not AppStatus.AVAILABLE and available is not None:
        problems.append(f"{where}.availableVersion : null tant que l'application n'est pas disponible")
    if data["tag"] != "v{version}":
        problems.append(f"{where}.tag : v{{version}} attendu")

    assets = _parse_assets(data["assets"], f"{where}.assets", problems, convention=True)
    executable = data["executable"] if isinstance(data["executable"], dict) else {}
    exe_name = executable.get("name", "")
    exe_path = executable.get("relativePath", "")
    if not (isinstance(exe_name, str) and re.fullmatch(r"[^\\/:]+\.exe", exe_name, re.IGNORECASE)):
        problems.append(f"{where}.executable.name : nom d'un .exe")
    if not safe_relative_exe(exe_path):
        problems.append(f"{where}.executable.relativePath : chemin relatif sûr vers un .exe")

    install = data["install"] if isinstance(data["install"], dict) else {}
    types = tuple(install.get("types", ()))
    if not types or any(kind not in INSTALL_TYPES for kind in types) or len(set(types)) != len(types):
        problems.append(f"{where}.install.types : portable et/ou installer")
    preferred = install.get("preferred")
    if preferred not in types:
        problems.append(f"{where}.install.preferred doit faire partie de install.types")
    installer = None
    if "installer" in types:
        raw = install.get("installer")
        if not isinstance(raw, dict):
            problems.append(f"{where}.install.installer manquant")
        else:
            if raw.get("technology") != "inno-setup":
                problems.append(f"{where}.install.installer.technology : seul inno-setup est pris en charge")
            if not _GUID.match(str(raw.get("appId", ""))):
                problems.append(f"{where}.install.installer.appId : {{GUID}} en majuscules")
            arguments = raw.get("silentArguments")
            if not isinstance(arguments, list) or not all(isinstance(arg, str) for arg in arguments):
                problems.append(f"{where}.install.installer.silentArguments : liste de chaînes")
                arguments = []
            elif not set(arguments) <= SILENT_ARGUMENTS:
                allowed = ", ".join(sorted(SILENT_ARGUMENTS))
                problems.append(f"{where}.install.installer.silentArguments : seulement {allowed}")
            key = str(raw.get("uninstallKey", ""))
            # Exactly this AppId's own Inno Setup entry: never the uninstall key of another program.
            own_keys = {rf"{hive}\{UNINSTALL_ROOT}\{raw.get('appId')}_is1".lower() for hive in ("HKCU", "HKLM")}
            if key.lower() not in own_keys:
                problems.append(f"{where}.install.installer.uninstallKey : HKCU\\...\\{{appId}}_is1 attendu")
            installer = InstallerInfo(
                technology=str(raw.get("technology")),
                app_id=str(raw.get("appId")),
                silent_arguments=tuple(arguments),
                uninstall_key=key,
                default_directory=raw.get("defaultDirectory"),
            )
        if assets is not None and assets.installer is None:
            problems.append(f"{where}.assets.installer requis quand install.types contient installer")

    user_data = []
    for entry in data["userData"] if isinstance(data["userData"], list) else []:
        if isinstance(entry, dict) and entry.get("path") and entry.get("content"):
            user_data.append(UserDataLocation(str(entry["path"]), str(entry["content"])))
        else:
            problems.append(f"{where}.userData : objets {{path, content}}")

    compatibility = data["compatibility"] if isinstance(data["compatibility"], dict) else {}
    first = compatibility.get("firstConventionVersion")
    if not (isinstance(first, str) and versions.is_strict(first)):
        problems.append(f"{where}.compatibility.firstConventionVersion : MAJOR.MINOR.PATCH")
        first = "0.0.0"
    legacy = []
    for index, rule in enumerate(compatibility.get("legacy", []) or []):
        rule_where = f"{where}.compatibility.legacy[{index}]"
        if not isinstance(rule, dict) or not _require(
            rule, ("versions", "assets", "executableRelativePath", "integrity"), rule_where, problems
        ):
            continue
        bounds = rule["versions"] if isinstance(rule["versions"], dict) else {}
        low, high = bounds.get("min"), bounds.get("max")
        if not (
            isinstance(low, str) and isinstance(high, str) and versions.is_strict(low) and versions.is_strict(high)
        ):
            problems.append(f"{rule_where}.versions : min et max MAJOR.MINOR.PATCH")
            continue
        rule_assets = _parse_assets(rule["assets"], f"{rule_where}.assets", problems, convention=False)
        if not safe_relative_exe(rule["executableRelativePath"]):
            problems.append(f"{rule_where}.executableRelativePath : chemin relatif sûr vers un .exe")
        if rule["integrity"] not in INTEGRITY_MODES:
            problems.append(f"{rule_where}.integrity : {', '.join(INTEGRITY_MODES)}")
        if rule_assets is not None:
            legacy.append(
                LegacyRule(
                    low,
                    high,
                    rule_assets,
                    str(rule["executableRelativePath"]),
                    str(rule["integrity"]),
                    str(rule.get("note", "")),
                )
            )

    if len(problems) != count or assets is None:
        return None
    return {
        "repository": repository,
        "channel": str(channel),
        "available_version": available,
        "tag_pattern": data["tag"],
        "assets": assets,
        "executable_name": exe_name,
        "executable_relative_path": exe_path,
        "install_types": types,
        "preferred_install": str(preferred),
        "installer": installer,
        "user_data": tuple(user_data),
        "legacy": tuple(legacy),
        "first_convention_version": first,
    }


def parse_applications(items: Any) -> tuple[AppEntry, ...]:
    """Validate catalogue entries on their own (the hidden applications of a secrets manifest).

    Same rules as in a catalogue; raises :class:`CatalogError` listing every problem, duplicates included.
    """
    problems: list[str] = []
    if not isinstance(items, list):
        raise CatalogError("applications : liste attendue")
    apps = [app for app in (_parse_app(item, problems) for item in items) if app is not None]
    _check_unique(apps, problems)
    if problems:
        raise CatalogError("\n".join(problems))
    return tuple(apps)


def _check_unique(apps: list[AppEntry], problems: list[str]) -> None:
    """No two applications share an id, an executable name or an installer AppId."""
    seen: dict[str, set[str]] = {"id": set(), "exe": set(), "appId": set()}
    for app in apps:
        keys = {
            "id": app.id,
            "exe": app.executable_name.lower(),
            "appId": app.installer.app_id if app.installer else "",
        }
        for kind, value in keys.items():
            if value and value in seen[kind]:
                problems.append(f"{kind} {value!r} utilisé par deux applications")
            seen[kind].add(value)


def parse_catalog(data: Any, source: str = "bundled") -> Catalog:
    """Validate a decoded catalogue. Raises :class:`CatalogError` listing every problem."""
    problems: list[str] = []
    if not isinstance(data, dict):
        raise CatalogError("catalogue : objet JSON attendu")
    if data.get("catalogVersion") != SUPPORTED_CATALOG_VERSION:
        problems.append(f"catalogVersion {data.get('catalogVersion')!r} non pris en charge")
    if data.get("releaseConvention") != SUPPORTED_CONVENTION:
        problems.append(f"releaseConvention {data.get('releaseConvention')!r} non prise en charge")
    updated = str(data.get("updated", ""))
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", updated):
        problems.append("updated : date AAAA-MM-JJ")
    revision = data.get("revision", 0)
    if type(revision) is not int or revision < 0:
        problems.append("revision : entier positif ou nul")
        revision = 0
    minimum = data.get("minLauncherVersion", "")
    if minimum and not (isinstance(minimum, str) and versions.is_strict(minimum)):
        problems.append("minLauncherVersion : MAJOR.MINOR.PATCH")
        minimum = ""
    icons = parse_icons(data.get("icons", {}), problems)
    raw_apps = data.get("applications")
    if not isinstance(raw_apps, list) or not raw_apps:
        problems.append("applications : liste non vide")
        raw_apps = []
    apps = [app for app in (_parse_app(item, problems) for item in raw_apps) if app is not None]
    _check_unique(apps, problems)
    if problems:
        raise CatalogError("\n".join(problems))
    return Catalog(
        catalog_version=data["catalogVersion"],
        updated=updated,
        publisher=str(data.get("publisher", "")),
        applications=tuple(apps),
        source=source,
        raw=data,
        revision=revision,
        minimum_launcher=minimum,
        icons=icons,
    )


def parse_icons(data: Any, problems: list[str]) -> dict[str, IconSpec]:
    """``icons`` lists the mascots a remote catalogue publishes: file name, SHA-256 and size of each PNG."""
    if not isinstance(data, dict):
        problems.append("icons : objet attendu")
        return {}
    icons = {}
    for name, spec in data.items():
        spec = spec if isinstance(spec, dict) else {}
        sha, size = spec.get("sha256"), spec.get("size")
        if not _ICON.match(name) or not (isinstance(sha, str) and _SHA256.match(sha)):
            problems.append(f"icons[{name}] : nom .png en minuscules et sha256 en hexadécimal minuscule")
        elif type(size) is not int or not 0 < size <= MAX_ICON_BYTES:
            problems.append(f"icons[{name}].size : entre 1 et {MAX_ICON_BYTES} octets")
        else:
            icons[name] = IconSpec(sha, size)
    return icons


def load_file(path: Path, source: str) -> Catalog:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise CatalogError(f"{path.name} illisible : {error}") from error
    return parse_catalog(data, source)


def remote_url_allowed(url: str) -> bool:
    """Only a raw file of a repository owned by an allowed account, over HTTPS."""
    match = re.fullmatch(r"https://raw\.githubusercontent\.com/([A-Za-z0-9-]+)/[A-Za-z0-9._-]+/[^?#\s]+\.json", url)
    return bool(match) and match.group(1) in ALLOWED_OWNERS and ".." not in url
