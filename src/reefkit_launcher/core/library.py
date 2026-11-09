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


class Filter(Enum):
    ALL = "Toutes"
    INSTALLED = "Installées"
    NOT_INSTALLED = "Non installées"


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

    def with_(self, **changes: object) -> AppView:
        return replace(self, **changes)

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
    if view.installation is not None and view.status in (Status.UPDATE_AVAILABLE, Status.DOWNLOADING, Status.ERROR):
        return [Action("launch", "Lancer la version installée")]
    return []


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


def apply_filter(views: Iterable[AppView], kind: Filter, query: str = "") -> list[AppView]:
    result = []
    for view in views:
        if kind is Filter.INSTALLED and not view.installed:
            continue
        if kind is Filter.NOT_INSTALLED and view.installed:
            continue
        if matches(view, query):
            result.append(view)
    return sorted(result, key=lambda v: _fold(v.app.display_name))


def human_size(size: int | None) -> str:
    if not size:
        return "—"
    value = float(size)
    for unit in ("o", "Ko", "Mo", "Go"):
        if value < 1024 or unit == "Go":
            return f"{value:.0f} {unit}" if unit == "o" else f"{value:.1f} {unit}".replace(".", ",")
        value /= 1024
    return f"{value:.1f} Go"
