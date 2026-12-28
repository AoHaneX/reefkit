"""What the interface shows for each application: status, main action, library filters."""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, replace
from enum import Enum

from reefkit_launcher.core import versions
from reefkit_launcher.core.catalog import AppEntry, AppStatus
from reefkit_launcher.core.detection import Installation
from reefkit_launcher.core.devaccess import DevAppState
from reefkit_launcher.core.github import ReleaseInfo
from reefkit_launcher.core.mascots import MascotVariant, official_id
from reefkit_launcher.core.resolver import ResolvedRelease


class Status(Enum):
    NOT_INSTALLED = "Non installée"
    UP_TO_DATE = "À jour"
    UPDATE_AVAILABLE = "Mise à jour disponible"
    DOWNLOADING = "Téléchargement…"
    INSTALLING = "Installation…"
    ERROR = "Erreur"
    IN_DEVELOPMENT = "En développement"
    PLANNED = "À venir"
    TEST_INSTALLED = "Version de test"
    UNINSTALLING = "Désinstallation…"


class Filter(Enum):
    ALL = "Toutes"
    INSTALLED = "Installées"
    NOT_INSTALLED = "Non installées"
    FAVORITES = "Favoris"


@dataclass(frozen=True)
class TaskState:
    stage: str  # verify | download | extract | install
    done: int = 0
    total: int = 0

    @property
    def fraction(self) -> float | None:
        return self.done / self.total if self.total else None


@dataclass(frozen=True)
class AppView:
    app: AppEntry
    installation: Installation | None = None
    release: ReleaseInfo | None = None
    resolved: ResolvedRelease | None = None
    release_error: str | None = None
    release_from_cache: bool = False
    task: TaskState | None = None
    error: str | None = None
    notes_unseen: bool = False
    postponed_version: str | None = None
    # Developer test builds: only ever set when GitHub confirmed the signed-in account can read the
    # private repository. ``None`` means the public view, identical for everyone else.
    dev: DevAppState | None = None
    # Isolated sandbox only: the copy installed on this PC, which the sandbox never modifies (read-only info).
    outside_sandbox: Installation | None = None
    # The mascot the user picked for this application (``None``: the official one, as in every older view).
    mascot: MascotVariant | None = None
    favorite: bool = False  # starred by the user (kept even when the application is not installed)
    news: str = ""  # why the blue dot shows (see core/news.py); empty: nothing new since the page was last opened

    def with_(self, **changes: object) -> AppView:
        return replace(self, **changes)

    @property
    def mascot_id(self) -> str:
        """Identity of the mascot shown: what its interactions and its cached renderings are keyed on."""
        return self.mascot.id if self.mascot else official_id(self.app.id)

    @property
    def mascot_icon(self) -> str | None:
        return self.mascot.icon if self.mascot else self.app.icon

    @property
    def available(self) -> bool:
        return self.app.status is AppStatus.AVAILABLE

    @property
    def greyed(self) -> bool:
        """Future applications: desaturated icon, still clickable to open their details."""
        return not self.available

    @property
    def test_build(self) -> bool:
        """A test build can be installed (developer access verified, an installable file exists)."""
        return bool(self.dev and self.dev.release and self.app.published)

    @property
    def test_update_available(self) -> bool:
        installation = self.installation
        if not self.test_build or installation is None or not installation.development:
            return False
        return versions.is_newer(self.dev.release.version, installation.version)

    @property
    def installed(self) -> bool:
        return self.installation is not None

    @property
    def update_available(self) -> bool:
        return bool(
            self.installation and self.resolved and versions.is_newer(self.resolved.version, self.installation.version)
        )

    @property
    def latest_version(self) -> str | None:
        if self.release is not None:
            return self.release.version
        return self.app.available_version

    @property
    def status(self) -> Status:
        if self.task is not None:
            if self.task.stage == "uninstall":
                return Status.UNINSTALLING
            return Status.DOWNLOADING if self.task.stage in ("verify", "download") else Status.INSTALLING
        if self.error:
            return Status.ERROR
        if self.installation is None:
            if self.app.status is AppStatus.PLANNED:
                return Status.PLANNED
            if self.app.status is AppStatus.IN_DEVELOPMENT:
                return Status.IN_DEVELOPMENT
            return Status.NOT_INSTALLED
        if self.update_available:
            return Status.UPDATE_AVAILABLE
        if self.installation.development:
            return Status.TEST_INSTALLED
        return Status.UP_TO_DATE

    @property
    def download_size(self) -> int | None:
        if self.resolved is None:
            return None
        method = self.app.preferred_install
        if self.installation is not None and self.installation.kind == "installer":
            method = "installer"
        asset = self.resolved.asset_for(method) or self.resolved.portable
        return asset.size if asset else None


@dataclass(frozen=True)
class Action:
    key: str  # install | launch | update | cancel | busy | retry | unavailable | none
    label: str
    enabled: bool = True


def primary_action(view: AppView) -> Action:
    status = view.status
    if status is Status.DOWNLOADING:
        return Action("cancel", "Annuler")
    if status is Status.INSTALLING:
        return Action("busy", "Installation en cours", enabled=False)
    if status is Status.ERROR:
        return Action("retry", "Réessayer")
    if status in (Status.IN_DEVELOPMENT, Status.PLANNED):
        return Action("none", "", enabled=False)  # details only; test builds have their own panel
    if status is Status.NOT_INSTALLED:
        if view.resolved is None:
            return Action("unavailable", "Indisponible", enabled=False)
        return Action("install", "Installer")
    if status is Status.UPDATE_AVAILABLE and view.available:
        return Action("update", "Mettre à jour")
    if view.app.is_tool:
        return Action("none", "", enabled=False)  # a tool has no window: nothing to launch or open
    return Action("launch", "Lancer")


def dev_build_action(view: AppView) -> Action | None:
    """The developer panel's button; ``None`` when no verified test build can be installed."""
    if not view.test_build:
        return None
    if view.task is not None:
        return Action("busy", "Opération en cours", enabled=False)
    installation = view.installation
    if installation is not None and installation.development:
        if view.test_update_available:
            return Action("install-test", "Mettre à jour la version de test")
        return Action("install-test", "Réinstaller la version de test")
    return Action("install-test", "Installer la version de développement")


def secondary_actions(view: AppView) -> list[Action]:
    """Launching stays possible while an update is pending or downloading."""
    if view.app.is_tool:
        return []
    if view.installation is not None and view.status in (Status.UPDATE_AVAILABLE, Status.DOWNLOADING, Status.ERROR):
        return [Action("launch", "Lancer la version installée")]
    return []


@dataclass(frozen=True)
class MenuItem:
    """One entry of an application's context menu; ``key == "-"`` is a separator."""

    key: str  # open | launch | install | update | close | history | mascot | repair | uninstall | -
    label: str = ""
    enabled: bool = True
    tip: str = ""


SEPARATOR = MenuItem("-")


def menu_items(view: AppView, running: int = 0, history: bool = True, uninstall_reason: str | None = None):
    """The context menu of an application, from the same state as every other view of it.

    ``running``: instances detected; ``history``: a release history can exist (the app has a repository);
    ``uninstall_reason``: why ReefKit cannot uninstall this copy, ``None`` when it can.
    """
    busy = view.task is not None
    items = [MenuItem("open", "Voir la fiche")]
    if view.installation is not None:
        if not view.app.is_tool:
            items.append(MenuItem("launch", "Lancer", not busy, "Opération en cours" if busy else ""))
        update_tip = "" if view.update_available else "Aucune mise à jour disponible"
        if view.update_available and view.resolved:
            label = f"Mettre à jour vers {view.resolved.version}"
        else:
            label = "Mettre à jour"
        items.append(MenuItem("update", label, view.update_available and not busy, update_tip))
        if running and not view.app.is_tool:
            plural = "s" if running > 1 else ""
            items.append(MenuItem("close", f"Fermer {running} instance{plural} ouverte{plural}", not busy))
    else:
        action = primary_action(view)
        if action.key == "install":
            items.append(MenuItem("install", "Installer", True))
        elif busy:
            items.append(MenuItem("install", "Installer", False, "Opération en cours"))
        else:
            reason = {
                "none": f"{view.app.display_name} n'est pas encore disponible au téléchargement.",
                "unavailable": "Aucune version installable pour le moment.",
            }.get(action.key, "")
            items.append(MenuItem("install", "Installer", False, reason))
    if history:
        items += [SEPARATOR, MenuItem("history", "Historique des versions")]
    if view.installation is not None:
        allowed = not busy and not uninstall_reason
        items += [SEPARATOR, MenuItem("uninstall", "Désinstaller…", allowed, uninstall_reason or "")]
    return items


def manage_items(
    view: AppView,
    folder_exists: bool = True,
    has_repository: bool = True,
    uninstall_reason: str | None = None,
    has_portfolio: bool = False,
    repairable: bool = False,
) -> list[MenuItem]:
    """The « ⋯ » menu of the details page: secondary actions only, impossible ones left out.

    « Lancer » and « Mettre à jour » stay on the page itself, so they are never repeated here. « Thème de la
    mascotte » is always there: every application has at least its official mascot. A tool's page
    has no version history block: its menu also searches for updates and opens the release notes.
    """
    busy = view.task is not None
    items: list[MenuItem] = []
    installation = view.installation
    if installation is not None:
        if folder_exists:
            items.append(MenuItem("folder", "Ouvrir le dossier d'installation"))
        if installation.executable.is_file() and not view.app.is_tool:
            items.append(MenuItem("shortcut", "Créer un raccourci sur le bureau"))
    if has_repository:
        items.append(MenuItem("github", "Voir sur GitHub"))
    if has_portfolio:
        items.append(MenuItem("portfolio", "Voir la page du projet"))
    items.append(MenuItem("mascot", "Thème de la mascotte"))
    if repairable:  # only for a copy ReefKit manages, see Controller.can_repair
        items.append(MenuItem("repair", "Réparer l'installation", not busy, "Opération en cours" if busy else ""))
    if installation is not None and uninstall_reason is None:
        items += [SEPARATOR, MenuItem("uninstall", "Désinstaller…", not busy, "Opération en cours" if busy else "")]
    if view.app.is_tool:
        versions = [MenuItem("check", "Vérifier les mises à jour")]
        if has_repository:
            versions.append(MenuItem("history", "Notes de version"))
        items = versions + ([SEPARATOR] if items else []) + items
    return items


def ordered_ids(saved: Iterable[object], ids_in_default_order: list[str]) -> list[str]:
    """The user's order of the sidebar, robust to anything in the saved list.

    Unknown ids (removed from the catalogue), duplicates and non-strings are ignored; applications not yet
    in the saved order keep their default place relative to their neighbours (appended at the end).
    """
    known = set(ids_in_default_order)
    result: list[str] = []
    for item in saved if isinstance(saved, list | tuple) else []:
        if isinstance(item, str) and item in known and item not in result:
            result.append(item)
    result += [app_id for app_id in ids_in_default_order if app_id not in result]
    return result


def grouped_order(order: list[str], installed: set[str]) -> list[str]:
    """Installed applications first, then the others, each group keeping its relative ``order``."""
    return [app_id for app_id in order if app_id in installed] + [app_id for app_id in order if app_id not in installed]


def move(order: list[str], app_id: str, index: int) -> list[str]:
    """``order`` with ``app_id`` moved to ``index`` (clamped); never loses nor duplicates an entry."""
    if app_id not in order:
        return list(order)
    result = [item for item in order if item != app_id]
    result.insert(max(0, min(index, len(result))), app_id)
    return result


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def matches(view: AppView, query: str) -> bool:
    needle = _fold(query.strip())
    if not needle:
        return True
    haystack = _fold(view.app.display_name)
    compact = haystack.replace("'", "").replace(" ", "")
    return needle in haystack or needle.replace(" ", "") in compact


def apply_filter(
    views: Iterable[AppView], kind: Filter, query: str = "", favorites_first: bool = False
) -> list[AppView]:
    result = []
    for view in views:
        if kind is Filter.INSTALLED and not view.installed:
            continue
        if kind is Filter.NOT_INSTALLED and view.installed:
            continue
        if kind is Filter.FAVORITES and not view.favorite:
            continue
        if matches(view, query):
            result.append(view)
    # Alphabetical either way; « favorites first » only puts the starred ones in front of the rest.
    return sorted(result, key=lambda v: (not (favorites_first and v.favorite), _fold(v.app.display_name)))


def human_size(size: int | None) -> str:
    if not size:
        return "—"
    value = float(size)
    for unit in ("o", "Ko", "Mo", "Go"):
        if value < 1024 or unit == "Go":
            return f"{value:.0f} {unit}" if unit == "o" else f"{value:.1f} {unit}".replace(".", ",")
        value /= 1024
    return f"{value:.1f} Go"
