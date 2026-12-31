"""Application state for the interface: one :class:`AppView` per catalogue entry, updated on the GUI thread.

Blocking work (GitHub, downloads, installs, cache cleaning) runs through :class:`TaskRunner`; results come
back here through queued signals, so ``views`` is only ever touched from the GUI thread.
"""

from __future__ import annotations

import contextlib
import dataclasses
import logging
import sys
import threading
import time
from collections.abc import Collection
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from reefkit_launcher import APP_NAME, LAUNCHER_REPOSITORY, __version__
from reefkit_launcher.core import (
    cache,
    mascots,
    news,
    preferences,
    processes,
    reef_secrets,
    shortcuts,
    stable_path,
    versions,
    windows,
)
from reefkit_launcher.core.catalog import AppEntry, Catalog
from reefkit_launcher.core.detection import Installation, Probes, detect, validate_manual_choice
from reefkit_launcher.core.devaccess import DevAccessError, DeveloperAccess, DevRelease, DevSnapshot, GhCliProvider
from reefkit_launcher.core.downloader import DownloadCancelled
from reefkit_launcher.core.github import (
    AssetInfo,
    FetchResult,
    GitHubClient,
    HistoryEntry,
    HistoryResult,
    Offline,
    ReleaseInfo,
)
from reefkit_launcher.core.http import MAX_PARALLEL_REQUESTS, Transport, UrllibTransport
from reefkit_launcher.core.installer import (
    AppRunning,
    InstallCancelled,
    InstallError,
    InstallManager,
    Progress,
    RepairResult,
    VersionUnavailable,
)
from reefkit_launcher.core.launching import LaunchError, launch
from reefkit_launcher.core.library import AppView, Status, TaskState, grouped_order, ordered_ids
from reefkit_launcher.core.mascots import MascotVariant
from reefkit_launcher.core.processes import CloseResult, ProcessInfo, ProcessProbe
from reefkit_launcher.core.remote_catalog import CatalogStore, RefreshOutcome, source_for
from reefkit_launcher.core.resolver import ResolvedRelease, has_trusted_hash, release_for_install, resolve
from reefkit_launcher.core.self_update import LauncherUpdate, find_update, prepare_update
from reefkit_launcher.core.storage import DEVELOPMENT, STABLE, InstallRecord, Settings, StateStore, write_json_atomic
from reefkit_launcher.core.tools import TOOL_ID
from reefkit_launcher.core.uninstall import Uninstaller, UninstallResult
from reefkit_launcher.core.usage import Snapshot, Usage
from reefkit_launcher.paths import AppPaths, bundled_catalog, bundled_secrets, is_frozen, is_sandbox, sandbox_isolated
from reefkit_launcher.ui.mascot_effects import TEST_SOUND, hub, play_sound, set_playback, set_remote_interactions
from reefkit_launcher.ui.tasks import Task, TaskRunner
from reefkit_launcher.ui.widgets import icon_epoch, set_remote_icons

log = logging.getLogger(__name__)

PERIODIC_CHECK_MS = 6 * 60 * 60 * 1000
STARTUP_CHECK_DELAY_MS = 1500
USAGE_FLUSH_MS = 2 * 60 * 1000  # the usage counters are written together, never per event
PROCESS_SCAN_MS = 3000  # light: one process list every 3 s, in a worker, while the window is in front
PROCESS_SCAN_HIDDEN_MS = 30_000  # nobody reads the result in the tray: a slow heartbeat
SHUTDOWN_WAIT_MS = 1500  # only checks and scans left: cancelled, a blocked network read is not waited for
SHUTDOWN_TASKS_WAIT_MS = 8000  # an install, uninstall, download... is still working: give it time to stop
SILENT_REQUESTS_BEFORE_STOP = 2
LAUNCHER_KEY = "\0launcher"  # in the check's job table, apart from every application id
PROGRESS_INTERVAL_S = 0.1  # at most 10 refreshes per second within one stage
RUN_VALUE_NAME = APP_NAME
# What an install request was, so "Réessayer" runs the same one again.
PUBLIC = "public"
DEV = "dev"
VERSION = "version:"  # followed by the version asked for in the history window


def user_message(error: BaseException) -> str:
    return getattr(error, "user_message", None) or str(error) or type(error).__name__


def startup_command() -> str:
    if is_frozen():
        return f'"{sys.executable}" --minimized'
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    interpreter = pythonw if pythonw.is_file() else Path(sys.executable)
    return f'"{interpreter}" -m reefkit_launcher --minimized'


class Controller(QObject):
    views_changed = Signal()
    view_changed = Signal(str)
    checking_changed = Signal(bool)
    notify = Signal(str, str)  # tray balloon: title, text
    message = Signal(str, str)  # in-app banner: level (info | error), text
    running_conflict = Signal(str)  # app id whose update needs the app closed
    developer_changed = Signal()  # developer session or test builds refreshed
    instances_changed = Signal()  # running instances detected per application changed
    close_finished = Signal(str, object, bool)  # app id, CloseResult, forced
    close_failed = Signal(str)  # app id: the close task itself failed (process list unavailable…)
    history_loaded = Signal(str, object)  # app id, HistoryResult
    order_changed = Signal()  # sidebar order saved
    favorites_changed = Signal()  # a star was added or removed, or « favourites first » was switched
    launcher_mascot_changed = Signal()  # the mascot of the logo (Rift) was changed, or the one chosen is gone
    cache_changed = Signal()  # the cache was measured or cleared: ``cache_usage`` is up to date
    uninstall_blocked = Signal(str)  # app id still running when asked to uninstall
    catalog_changed = Signal()  # a catalogue was adopted, or its status (source, date, last error) moved
    launcher_update_changed = Signal(object)
    launcher_download_changed = Signal()
    first_install = Signal(str, bool)  # app id installed for the first time, by an automatic task
    repair_unavailable = Signal(str, str)  # app id, installed version that can no longer be fetched

    def __init__(
        self,
        paths: AppPaths,
        settings: Settings,
        transport: Transport | None = None,
        probes: Probes | None = None,
        parent: QObject | None = None,
        developer: DeveloperAccess | None = None,
        process_probe: ProcessProbe | None = None,
    ) -> None:
        super().__init__(parent)
        self.paths = paths
        self.settings = settings
        self.transport = transport or UrllibTransport()
        self.probes = probes or Probes(include_system=not sandbox_isolated())
        # An isolated sandbox still *reads* the PC's installations, only to tell the user they exist.
        self._system_probes = (
            None if self.probes.include_system else dataclasses.replace(self.probes, include_system=True)
        )
        self.state = StateStore(paths.state_file)
        self.usage = Usage(paths.usage_file, enabled=settings.usage_statistics)
        self.github = GitHubClient(self.transport, paths.cache)
        self.installer = InstallManager(
            paths.apps, paths.downloads, paths.logs, self.transport, self.state, self.probes, bin_root=paths.bin
        )
        self.runner = TaskRunner(self)
        self.developer = developer or DeveloperAccess(GhCliProvider(), paths.developer_file, paths.downloads)
        self.dev_snapshot: DevSnapshot | None = None
        self.dev_refreshing = False
        # Last install requested per application ("public" or "dev"): what "Réessayer" must run again.
        self._last_action: dict[str, str] = {}
        self.catalog_store = self._make_catalog_store()
        self.catalog_error: str | None = None  # why the last remote catalogue was not adopted
        # Every application seen this session (bundled included): an installed one dropped by a newer catalogue
        # stays in the library so it can still be launched, updated or uninstalled.
        self._known_apps: dict[str, AppEntry] = {app.id: app for app in self.catalog_store.bundled().applications}
        self.secrets = self.catalog_store.load_secrets()
        self._recheck = False  # a hidden application was unlocked while a check was running: ask again afterwards
        self._public: Catalog  # the catalogue in use before the hidden applications this user unlocked are added
        self.catalog: Catalog = self._adopt(self.catalog_store.load_offline())
        set_remote_icons(self._icons_dir())
        set_remote_interactions(self.catalog_store.load_animations())  # cache only: works offline
        self.views: dict[str, AppView] = {}
        self._tasks: dict[str, Task] = {}
        self._progress_at: dict[str, float] = {}
        self.abandoned_tasks = False  # True when shutdown left a blocked network read behind
        self._checking = False
        self.launcher_update: LauncherUpdate | None = None
        self._launcher_notified: str | None = None
        self.launcher_download: Task | None = None
        self.prepared_launcher: tuple[Path, tuple[str, ...]] | None = None
        self.offline = False
        self._cleaning = False
        self._measuring = False
        self._measure_again = False  # asked for while a measure ran: its figures may already be out of date
        self.cache_usage: list[cache.Usage] | None = None  # None: not measured yet
        self.cache_unmeasurable = False
        self._start_menu_busy = False
        self._start_menu_again = False
        self._timer = QTimer(self)
        self._timer.setInterval(PERIODIC_CHECK_MS)
        self._timer.timeout.connect(lambda: self.check_updates(manual=False))
        # Running instances: one timer, one scan at a time, in a worker thread.
        self.process_probe = process_probe or ProcessProbe()
        self.instances: dict[str, tuple[ProcessInfo, ...]] = {}
        self._scanning = False
        self._closing: set[str] = set()
        self._scan_timer = QTimer(self)
        self._scan_timer.setInterval(PROCESS_SCAN_MS)
        self._scan_timer.timeout.connect(self.scan_processes)
        self.uninstaller = Uninstaller(
            paths.apps,
            self.state,
            self.probes,
            running=lambda folder: self.installer.running(folder),
            logs=paths.logs,
            bin_root=paths.bin,
        )
        self.apply_media_settings()
        self._launcher_shown = (self.launcher_mascot(), icon_epoch())
        self.rebuild_views()
        self.sync_news()
        self._usage_timer = QTimer(self)
        self._usage_timer.setInterval(USAGE_FLUSH_MS)
        self._usage_timer.timeout.connect(self.usage.flush)
        self._usage_timer.start()
        hub.clicked.connect(self._mascot_clicked)
        hub.animated.connect(self._mascot_animated)
        self._counting_mascots = True
        self.usage.count("launcher_opens")

    # --- catalogue and views -----------------------------------------------------------------------

    def _make_catalog_store(self) -> CatalogStore:
        source = source_for(self.settings.official_catalog, self.settings.remote_catalog_url)
        return CatalogStore(bundled_catalog(), self.paths.cache, source, secrets_path=bundled_secrets())

    def _icons_dir(self) -> Path | None:
        """Mascots downloaded with the catalogue in use, or for the signed secrets; none when neither applies."""
        signed_secrets = (
            bool(self.secrets.icons) and self.catalog_store.source is not None and self.catalog_store.source.signed
        )
        return self.catalog_store.icons_dir if self.catalog.source in ("cache", "remote") or signed_secrets else None

    def _retain_installed(self, catalog: Catalog) -> Catalog:
        """Never hide an installed application because a catalogue no longer lists it (nothing is uninstalled)."""
        self._known_apps.update({app.id: app for app in catalog.applications})
        listed = {app.id for app in catalog.applications}
        kept = tuple(
            app
            for app in self._known_apps.values()
            if app.id not in listed and detect(app, self.state.record(app.id), self.probes) is not None
        )
        return dataclasses.replace(catalog, applications=(*catalog.applications, *kept)) if kept else catalog

    def _adopt(self, public: Catalog) -> Catalog:
        """``public`` plus the hidden applications this user unlocked, and any installed one a catalogue dropped."""
        self._public = public
        return self._retain_installed(reef_secrets.with_unlocked(public, self.secrets, self.state.state.unlocked))

    def _reload_catalog(self) -> None:
        """Use the offline catalogue of the current settings at once (source turned on, off or changed)."""
        self.catalog_store = self._make_catalog_store()
        self.secrets = self.catalog_store.load_secrets()
        self.catalog = self._adopt(self.catalog_store.load_offline())
        self.catalog_error = None
        set_remote_icons(self._icons_dir())
        set_remote_interactions(self.catalog_store.load_animations())
        self.rebuild_views()
        self._sync_mascots()
        self.catalog_changed.emit()

    def apps(self) -> list[AppEntry]:
        return list(self.catalog.visible)

    def view(self, app_id: str) -> AppView | None:
        return self.views.get(app_id)

    def rebuild_views(self, announce: bool = True) -> None:
        """Detection plus the last cached release of every visible application (works offline)."""
        previous = self.views
        views = {}
        for app in self.catalog.visible:
            old = previous.get(app.id)
            cached = self.github.cached(app.repository, app.channel) if app.public_downloads else None
            release = cached.release if cached else None
            view = AppView(
                app=app,
                release=release,
                resolved=resolve(app, release) if release else None,
                release_from_cache=True,
                task=old.task if old else None,
                error=old.error if old else None,
                release_error=old.release_error if old else None,
                dev=self._dev_state(app.id),
                mascot=self.mascot_of(app),
                favorite=app.id in self.settings.favorites,
            )
            views[app.id] = self._with_detection(view)
        self.views = views
        if announce:
            self.views_changed.emit()

    def _with_detection(self, view: AppView) -> AppView:
        app = view.app
        try:
            installation = detect(app, self.state.record(app.id), self.probes)
        except OSError as error:
            log.warning("detect.failed app=%s error=%s", app.id, error)
            installation = None
        outside = None
        if self._system_probes is not None:
            try:
                outside = detect(app, None, self._system_probes)
            except OSError:
                outside = None
            if installation is None and outside is not None:
                # Isolated sandbox: the PC's copy counts as installed (launch, version, history), read-only.
                installation = outside
        state = self.state.state
        seen = state.seen_notes.get(app.id)
        unseen = bool(installation and installation.version and seen and seen != installation.version)
        return view.with_(
            outside_sandbox=outside,
            installation=installation,
            notes_unseen=unseen,
            news=news.unread(app, view.latest_version, state.news_seen) if state.news_ready else "",
            postponed_version=self.state.state.postponed.get(app.id),
        )

    def _set(self, view: AppView) -> None:
        self.views[view.app.id] = view
        self.view_changed.emit(view.app.id)

    def update_count(self) -> int:
        return sum(1 for view in self.views.values() if view.update_available)

    # --- secrets and mascots ------------------------------------------------------------------------

    def redeem(self, code: str) -> reef_secrets.Redemption:
        """Apply a code of the « Secrets du récif »: record what is new, reveal unlocked applications.

        Nothing is installed; an unknown or repeated code changes nothing."""
        result = reef_secrets.redeem(self.secrets, code, self.state.state.unlocked)
        if result.status != reef_secrets.INVALID:
            self.usage.count("codes_used")  # the code itself is never kept
        if not result.new:
            return result
        self.usage.count("variants_unlocked", sum(1 for reward in result.new if reward.kind == "mascot"))
        today = date.today().isoformat()
        for reward in result.new:
            self._mark("unlocked", reward.id, today)
        if any(reward.kind == "application" for reward in result.new):
            self.catalog = self._adopt(self._public)
            self.rebuild_views()
            for reward in result.new:  # the unlock card already announced it: no blue dot for it
                if reward.kind == "application":
                    self.mark_news_seen(reward.app)
            self.catalog_changed.emit()
            if self._checking:
                self._recheck = True  # that check was not asked about it
            else:
                self.check_updates(manual=False)  # the new application's release is not known yet
        return result

    def mascot_of(self, app: AppEntry) -> MascotVariant:
        """The mascot shown for ``app``: the user's choice if it is still available, else the official one."""
        state = self.state.state
        return mascots.selected(app, self.secrets, state.unlocked, state.mascots.get(app.id))

    def mascot_owner(self, app_id: str) -> AppEntry | None:
        """Whoever has mascots: an application of the library, or ReefKit itself (``mascots.LAUNCHER_ID``)."""
        if app_id == mascots.LAUNCHER_ID:
            return mascots.launcher_entry()
        view = self.views.get(app_id)
        return view.app if view else None

    def mascot_variants(self, app_id: str) -> list[MascotVariant]:
        owner = self.mascot_owner(app_id)
        return mascots.variants(owner, self.secrets, self.state.state.unlocked) if owner else []

    def has_hidden_mascots(self, app_id: str) -> bool:
        owner = self.mascot_owner(app_id)
        return bool(owner) and mascots.has_hidden(owner, self.secrets, self.state.state.unlocked)

    def launcher_mascot(self) -> MascotVariant:
        """The mascot of the logo in the sidebar (Rift unless the user chose another one that is available)."""
        return self.mascot_of(mascots.launcher_entry())

    def set_mascot(self, app_id: str, variant_id: str | None) -> bool:
        """Choose the mascot of one application, or of ReefKit's logo (``None`` or the official id: the official
        one). Only this owner changes; an unavailable variant is refused."""
        owner = self.mascot_owner(app_id)
        if owner is None:
            return False
        if variant_id is not None and variant_id not in {v.id for v in self.mascot_variants(app_id)}:
            return False
        official = variant_id in (None, mascots.official_id(app_id))
        self._mark("mascots", app_id, None if official else variant_id)
        view = self.views.get(app_id)
        if view is not None:
            self._set(view.with_(mascot=self.mascot_of(view.app)))
        self._sync_mascots()
        return True

    def _sync_mascots(self) -> None:
        """After the registry moved: a view whose chosen variant vanished goes back to the official mascot (the
        choice itself stays stored, so the variant is used again if it returns)."""
        for app_id, view in list(self.views.items()):
            mascot = self.mascot_of(view.app)
            if mascot != view.mascot:
                self.views[app_id] = view.with_(mascot=mascot)
        launcher = (self.launcher_mascot(), icon_epoch())  # a picture replaced under the same name counts too
        if launcher != self._launcher_shown:
            self._launcher_shown = launcher
            self.launcher_mascot_changed.emit()

    # --- update checks ------------------------------------------------------------------------------

    @property
    def checking(self) -> bool:
        return self._checking

    def start(self) -> None:
        """Called once the window exists: schedule the startup check and the periodic one."""
        if not is_sandbox():
            self._take_setup_requests()
        if self.settings.check_updates_automatically or self.settings.requested_installs:
            # The context object cancels the timer if the controller dies first (seen firing into deleted objects).
            QTimer.singleShot(STARTUP_CHECK_DELAY_MS, self, lambda: self.check_updates(manual=False))
        if self.developer.configured():
            # Only a developer who created developer.json ever triggers GitHub CLI.
            QTimer.singleShot(STARTUP_CHECK_DELAY_MS, self, self.refresh_developer)
        self.heal_stable_paths()
        self.apply_periodic_setting()
        self._scan_timer.start()
        self.scan_processes()
        self.sync_start_menu()
        uninstaller = self.uninstaller
        self.runner.start(lambda report, cancelled: uninstaller.purge_trash(), lambda _n: None, lambda _e: None)

    def heal_stable_paths(self) -> None:
        """Recreate a tool's stable launch point if it vanished or points at another version."""
        for view in self.views.values():
            record = self.state.record(view.app.id)
            if view.app.is_tool and view.installation is not None and view.installation.managed and record:
                self.installer.sync_stable_path(view.app, record)

    def launch_point(self, view: AppView) -> Path | None:
        """The path to give an assistant: the stable one when it leads to the installed version, else the real one."""
        installation = view.installation
        if installation is None:
            return None
        stable = stable_path.stable_executable(self.paths.bin, view.app.id, view.app.executable_relative_path)
        current = stable_path.target_of(self.paths.bin, view.app.id) == installation.directory.resolve()
        if current and installation.executable.is_file():
            return stable
        return installation.executable

    def apply_periodic_setting(self) -> None:
        if self.settings.check_updates_automatically:
            self._timer.start()
        else:
            self._timer.stop()

    def check_updates(self, manual: bool = True) -> None:
        if self._checking:
            return
        if self._cleaning:  # the cleaning task is emptying the folders a check writes to
            if manual:
                self.message.emit("error", "Nettoyage du cache en cours : réessayez dans un instant.")
            return
        self._checking = True
        self.checking_changed.emit(True)
        store = self.catalog_store
        github = self.github
        secrets, unlocked = self.secrets, dict(self.state.state.unlocked)  # read here, not from the worker thread
        launcher_executable = (
            Path(sys.executable) if sys.platform == "win32" and is_frozen() and not is_sandbox() else None
        )

        def work(report, cancelled):
            outcome = store.refresh(self.transport)
            lock = threading.Lock()
            tally = {"answered": 0, "silent": 0}
            skipped = object()  # not asked: GitHub looked out of reach at that moment

            def fetch(repository: str, channel: str = "latest") -> FetchResult | object | None:
                if cancelled():
                    return None
                with lock:  # two silent requests and no answer at all: GitHub is out of reach, the cache serves
                    unreachable = tally["silent"] >= SILENT_REQUESTS_BEFORE_STOP and not tally["answered"]
                if unreachable:
                    return skipped
                result = github.fetch_latest(repository, channel)
                with lock:
                    tally["silent" if isinstance(result.error, Offline) else "answered"] += 1
                return result

            def fetch_all(jobs: dict[str, tuple[str, str]]) -> dict[str, object]:
                with ThreadPoolExecutor(MAX_PARALLEL_REQUESTS) as pool:
                    futures = {key: pool.submit(fetch, *job) for key, job in jobs.items()}
                return {key: future.result() for key, future in futures.items()}

            # planned and in-development apps have nothing public to check
            # the hidden applications this user unlocked are asked about like any other
            catalog = reef_secrets.with_unlocked(outcome.catalog, outcome.secrets or secrets, unlocked)
            jobs = {app.id: (app.repository, app.channel) for app in catalog.visible if app.public_downloads}
            if launcher_executable is not None:
                jobs[LAUNCHER_KEY] = (LAUNCHER_REPOSITORY, "latest")
            fetched = fetch_all(jobs)
            left_out = {key: jobs[key] for key, value in fetched.items() if value is skipped}
            if left_out and tally["answered"]:  # two early failures while others were still on their way: ask again
                fetched.update(fetch_all(left_out))
            for key, job in left_out.items():
                if fetched[key] is skipped:
                    fetched[key] = github.offline_result(*job)
            launcher = fetched.pop(LAUNCHER_KEY, None)
            results = {key: value for key, value in fetched.items() if value is not None}
            update = find_update(launcher, launcher_executable) if launcher is not None else None
            return outcome, results, launcher, update

        self.runner.start(work, lambda result: self._on_checked(result, manual, store), self._on_check_failed)

    def _take_setup_requests(self) -> None:
        requested = [app_id for app_id in self.views if windows.take_setup_request(app_id)]
        if requested:
            self.settings.requested_installs = list(dict.fromkeys(self.settings.requested_installs + requested))
            self.save_settings()

    def _install_requested(self) -> None:
        """The installer's boxes: install each application once, as soon as a version can be downloaded."""
        for app_id in list(self.settings.requested_installs):
            view = self.views.get(app_id)
            if view is None or (view.installation is None and view.resolved is None):
                continue  # offline: asked again at the next check
            self.settings.requested_installs.remove(app_id)
            self.save_settings()
            if view.installation is None:
                self.install(app_id)

    def _on_check_failed(self, error: BaseException) -> None:
        self._checking = False
        self.checking_changed.emit(False)
        self.message.emit("error", f"Vérification impossible : {user_message(error)}")

    def _on_checked(
        self,
        result: tuple[RefreshOutcome, dict[str, FetchResult], FetchResult | None, LauncherUpdate | None],
        manual: bool,
        store: CatalogStore,
    ) -> None:
        outcome, results, launcher, update = result
        self._checking = False
        if store is not self.catalog_store:  # the source changed during the check: ask the new one, not this answer
            self.checking_changed.emit(False)
            self.check_updates(manual)
            return
        self.secrets = outcome.secrets or self.secrets
        set_remote_interactions(outcome.animations)  # a mascot on screen picks it up at its next click
        catalog = self._adopt(outcome.catalog)
        self.catalog_error = outcome.error
        if outcome.refreshed:
            self.settings.catalog_last_refresh = datetime.now().isoformat(timespec="seconds")
        redraw = outcome.changed or catalog.applications != self.catalog.applications
        self.catalog = catalog
        if redraw:
            set_remote_icons(self._icons_dir())
            self.rebuild_views(announce=False)  # views_changed follows once the releases are in
        self._sync_mascots()
        self.catalog_changed.emit()
        for app_id, fetched in results.items():
            view = self.views.get(app_id)
            if view is None:
                continue
            release = fetched.release
            self.views[app_id] = self._with_detection(
                view.with_(
                    release=release,
                    resolved=resolve(view.app, release) if release else None,
                    release_from_cache=fetched.from_cache,
                    release_error=user_message(fetched.error) if fetched.error else None,
                )
            )
        self.sync_news()
        self.offline = bool(results) and all(isinstance(item.error, Offline) for item in results.values())
        self.settings.last_check = datetime.now().isoformat(timespec="seconds")
        self.save_settings()
        self.views_changed.emit()
        self.checking_changed.emit(False)
        updating_launcher = self.launcher_download is not None or self.prepared_launcher is not None
        if launcher is not None and launcher.error is None and not updating_launcher:
            self.launcher_update = update
            self.launcher_update_changed.emit(self.launcher_update)
        if self.launcher_update and self._launcher_notified != self.launcher_update.version:
            self._launcher_notified = self.launcher_update.version
            self.notify.emit("Mise à jour de ReefKit", f"ReefKit {self.launcher_update.version} est disponible.")
        if manual:
            count = self.update_count() + int(self.launcher_update is not None)
            if self.offline:
                self.message.emit("error", "Hors ligne : les informations affichées proviennent du cache.")
            elif count:
                self.message.emit("info", f"{count} mise(s) à jour disponible(s).")
            elif launcher is not None and launcher.error is not None:
                self.message.emit("error", f"Vérification de ReefKit impossible : {user_message(launcher.error)}")
            else:
                self.message.emit("info", "Toutes les applications sont à jour.")
        self._install_requested()
        self._announce_updates()
        if self.settings.install_updates_automatically:
            self._auto_install()
        if self._recheck:
            self._recheck = False
            self.check_updates(manual=False)

    def _announce_updates(self) -> None:
        """One tray notification per new version, never repeated."""
        for view in self.views.values():
            if not view.update_available or view.resolved is None:
                continue
            version = view.resolved.version
            if self.state.state.notified.get(view.app.id) == version:
                continue
            self._mark("notified", view.app.id, version)
            self.notify.emit(
                "Mise à jour disponible",
                f"{view.app.display_name} {version} est disponible (installée : {view.installation.version}).",
            )

    def _auto_install(self) -> None:
        """Only verified updates of installs ReefKit manages, never while the application runs."""
        for view in list(self.views.values()):
            if not view.update_available or view.installation is None or not view.installation.managed:
                continue
            if view.installation.development:
                continue  # a test build is only ever replaced by the developer's choice
            if view.task is not None or self.installer.is_busy(view.app.id):
                continue
            if view.postponed_version == (view.resolved.version if view.resolved else None):
                continue
            if not view.app.is_tool and self.installer.is_running(view.installation.directory):
                self.notify.emit(
                    "Mise à jour reportée",
                    f"{view.app.display_name} est ouverte : la mise à jour sera proposée plus tard.",
                )
                continue
            log.info("auto_update.start app=%s", view.app.id)
            self.install(view.app.id, automatic=True)

    # --- install / update / cancel ------------------------------------------------------------------

    def install(self, app_id: str, automatic: bool = False) -> None:
        view = self.views.get(app_id)
        if view is None or view.resolved is None or app_id in self._tasks:
            return
        if self._cleaning:  # the cleaning task empties Downloads\, where this install would download
            if not automatic:
                self.message.emit("error", "Nettoyage du cache en cours : réessayez dans un instant.")
            return
        self._last_action[app_id] = PUBLIC
        current = view.installation
        busy = current is not None and current.managed and not view.app.is_tool  # a tool's server may stay open
        if busy and self.installer.is_running(current.directory):
            if automatic:
                return
            self.running_conflict.emit(app_id)
            return
        resolved, app, installer = view.resolved, view.app, self.installer
        self._set(view.with_(task=TaskState("verify"), error=None))

        def work(report, cancelled):
            return installer.install(app, resolved, current, report, cancelled)

        task = self.runner.start(
            work,
            lambda record: self._on_installed(app_id, record, automatic),
            lambda error: self._on_install_failed(app_id, error, automatic),
            lambda progress: self._on_progress(app_id, progress),
        )
        self._tasks[app_id] = task

    def _on_progress(self, app_id: str, progress: Progress) -> None:
        view = self.views.get(app_id)
        if view is None or progress.stage == "done":
            return
        now = time.monotonic()
        same_stage = view.task is not None and view.task.stage == progress.stage
        # A stage change always goes through; ticks inside a stage are dropped, as the 256 KiB / per-file
        # signals would otherwise rebuild every page dozens of times a second (the next stage shows the end).
        finishing = bool(progress.total) and progress.done == progress.total  # the bar must reach its end
        if same_stage and not finishing and now - self._progress_at.get(app_id, 0.0) < PROGRESS_INTERVAL_S:
            return
        self._progress_at[app_id] = now
        self._set(view.with_(task=TaskState(progress.stage, progress.done, progress.total)))

    def _on_installed(self, app_id: str, record: InstallRecord, automatic: bool, postpone: str | None = None) -> None:
        self._tasks.pop(app_id, None)
        view = self.views.get(app_id)
        if view is None:
            return
        previous = view.installation.version if view.installation else None
        self._set(view.with_(task=None, error=None))  # first: a failed state write must not leave it busy
        self._mark("postponed", app_id, None)
        if postpone:  # an older version was chosen on purpose: the newer one is not installed behind its back
            self._mark("postponed", app_id, postpone)
        if previous is None:
            self._mark("seen_notes", app_id, record.version)  # fresh install: nothing "new" to flag
        if not record.development:  # a repair or a return to an older version is neither
            if previous is None:
                self.usage.count("installs")
            elif versions.is_newer(record.version, previous):
                self.usage.count("updates")
        updated = self._with_detection(self.views[app_id])
        self._set(updated)
        self.views_changed.emit()
        verb = "mise à jour" if previous else "installée"
        text = f"{view.app.display_name} {record.version} {verb}."
        if previous is not None and versions.is_newer(previous, record.version):  # what was done, not what is newest
            text = f"{view.app.display_name} ramenée à la version {record.version}."
        if postpone:
            text += (
                f" La version {postpone} n'est pas installée automatiquement ; « Mettre à jour » la remet quand vous "
                "voulez."
            )
        if record.development:
            text = f"{view.app.display_name} {record.version} installée (version de test)."
        self.message.emit("info", text)
        if automatic:
            self.notify.emit("Mise à jour installée", text)
        self.sync_start_menu()
        if previous is None and not record.development:
            self.first_install.emit(app_id, automatic)

    def _on_install_failed(self, app_id: str, error: BaseException, automatic: bool = False) -> None:
        self._tasks.pop(app_id, None)
        view = self.views.get(app_id)
        if view is None:
            return
        # Only a real user cancellation is silent; installer failures (elevation, Inno exit codes) are errors.
        if isinstance(error, DownloadCancelled | InstallCancelled):
            self._set(view.with_(task=None, error=None))
            self.message.emit("info", f"{view.app.display_name} : opération annulée.")
            return
        if isinstance(error, AppRunning):
            self._set(view.with_(task=None))
            if automatic:
                # Opened between the check and the install: no dialog for an update nobody asked for right now;
                # the next check tries again.
                log.info("update.auto_deferred app=%s reason=running", app_id)
                return
            self.running_conflict.emit(app_id)
            return
        self._set(view.with_(task=None, error=user_message(error)))
        self.message.emit("error", f"{view.app.display_name} : {user_message(error)}")

    # --- a chosen version (from the history) -------------------------------------------------------------------

    def version_install_reason(self, app_id: str, entry: HistoryEntry) -> str:
        """``""`` when the history window may offer « Installer cette version » for ``entry``, else why not."""
        view = self.views.get(app_id)
        if view is None or not view.app.public_downloads:
            return "Cette application n'est pas téléchargeable."
        if self.is_pc_copy(app_id):
            return "Copie du PC : le bac à sable ne la modifie jamais."
        if view.task is not None:
            return "Une opération est déjà en cours pour cette application."
        current = view.installation
        resolved, reason = release_for_install(view.app, entry, self.installer.choose_method(view.app, current))
        if resolved is None:
            return reason
        if current is not None and versions.parse(current.version) == versions.parse(resolved.version):
            return "C'est la version installée (« Réparer » la réinstalle)."
        if current is not None and current.kind == "installer" and versions.is_newer(current.version, resolved.version):
            return "Un retour en arrière n'est pas possible sur une copie installée par l'installeur Windows."
        return ""

    def install_version(self, app_id: str, version: str) -> None:
        """Install exactly ``version`` (a published, verifiable release), older ones included; worker thread.

        Everything is checked again with GitHub's data in the worker. The version replaced stays on disk
        (« Restaurer »), and when a newer release exists it is deferred, so the automatic installation does not put
        it straight back; « Mettre à jour » takes it whenever the user wants.
        """
        view = self.views.get(app_id)
        if view is None or app_id in self._tasks or not view.app.public_downloads or self.is_pc_copy(app_id):
            return
        if self._cleaning:
            self.message.emit("error", "Nettoyage du cache en cours : réessayez dans un instant.")
            return
        current = view.installation
        busy = current is not None and current.managed and not view.app.is_tool  # a tool's server may stay open
        if busy and self.installer.is_running(current.directory):
            self.message.emit("error", f"{view.app.display_name} est ouverte : fermez-la, puis réessayez.")
            return
        self._last_action[app_id] = f"{VERSION}{version}"
        app, installer, github = view.app, self.installer, self.github
        newest = view.resolved.version if view.resolved else None

        def work(report, cancelled):
            release = github.find_release(app.repository, version)
            resolved = resolve(app, release) if release else None
            asset = resolved.asset_for(installer.choose_method(app, current)) if resolved else None
            if resolved is None or not has_trusted_hash(resolved, asset):
                raise VersionUnavailable(version)
            return installer.install(app, resolved, current, report, cancelled)

        def done(record: InstallRecord) -> None:
            older = bool(newest) and versions.is_newer(newest, record.version)
            self._on_installed(app_id, record, False, postpone=newest if older else None)

        self._set(view.with_(task=TaskState("verify"), error=None))
        self._tasks[app_id] = self.runner.start(
            work,
            done,
            lambda error: self._on_install_failed(app_id, error),
            lambda progress: self._on_progress(app_id, progress),
        )

    # --- repair ----------------------------------------------------------------------------------------------

    def repair_target(self, app_id: str) -> Installation | None:
        """The copy a repair would work on: the detected one, or the one ReefKit recorded when its executable is gone.

        A damaged copy is exactly the one detection no longer finds, so the record (portable, public channel) counts.
        """
        view = self.views.get(app_id)
        if view is None:
            return None
        if view.installation is not None:
            return view.installation
        record = self.state.record(app_id)
        if record and record.kind == "portable" and record.channel == STABLE and record.version:
            return Installation("portable", Path(record.executable), record.version, Path(record.directory), "ReefKit")
        return None

    def can_repair(self, app_id: str) -> bool:
        """The menu offers « Réparer » only for a copy ReefKit manages, of a published app and a known version."""
        view, current = self.views.get(app_id), self.repair_target(app_id)
        if view is None or current is None or not view.app.public_downloads or self.is_pc_copy(app_id):
            return False
        return current.managed and not current.development and versions.parse(current.version) is not None

    def repair(self, app_id: str) -> None:
        """Compare the installed version with its official package and replace what is damaged (worker thread).

        The window asked first. Nothing runs if the application is open, another operation is under way, or the
        exact version can no longer be downloaded and verified (``repair_unavailable``: the window offers the
        newest compatible one, never installs it by itself).
        """
        view, current = self.views.get(app_id), self.repair_target(app_id)
        if view is None or current is None or not self.can_repair(app_id) or app_id in self._tasks:
            return
        if self._cleaning:
            self.message.emit("error", "Nettoyage du cache en cours : réessayez dans un instant.")
            return
        if not view.app.is_tool and self.installer.is_running(current.directory):
            self.message.emit("error", f"{view.app.display_name} est ouverte : fermez-la, puis relancez la réparation.")
            return
        app, version, installer, github = view.app, current.version, self.installer, self.github
        latest = view.release
        known = latest if latest and versions.parse(latest.version) == versions.parse(version) else None

        def work(report, cancelled):
            release = known or github.find_release(app.repository, version)
            resolved = resolve(app, release) if release else None
            asset = resolved.asset_for("installer" if current.kind == "installer" else "portable") if resolved else None
            if resolved is None or not has_trusted_hash(resolved, asset):
                raise VersionUnavailable(version)
            return installer.repair(app, current, resolved, report, cancelled)

        def done(result: RepairResult) -> None:
            self._tasks.pop(app_id, None)
            latest = self.views.get(app_id)
            if latest is not None:
                self._set(self._with_detection(latest.with_(task=None, error=None)))
            self.views_changed.emit()
            self.message.emit("info", result.describe(app.display_name))

        def failed(error: BaseException) -> None:
            self._tasks.pop(app_id, None)
            latest = self.views.get(app_id)
            if latest is not None:
                self._set(latest.with_(task=None))
            if isinstance(error, DownloadCancelled | InstallCancelled):
                self.message.emit("info", f"{app.display_name} : réparation annulée.")
            elif isinstance(error, VersionUnavailable):
                self.repair_unavailable.emit(app_id, error.version)
            elif isinstance(error, AppRunning):
                self.message.emit("error", f"{app.display_name} est ouverte : fermez-la, puis relancez la réparation.")
            else:
                self.message.emit("error", f"{app.display_name} : {user_message(error)}")

        self._set(view.with_(task=TaskState("verify"), error=None))
        self._tasks[app_id] = self.runner.start(
            work, done, failed, lambda progress: self._on_progress(app_id, progress)
        )

    def cancel(self, app_id: str) -> None:
        task = self._tasks.get(app_id)
        if task:
            task.cancel()

    def retry(self, app_id: str) -> None:
        view = self.views.get(app_id)
        if view is None:
            return
        self._set(view.with_(error=None))
        last = self._last_action.get(app_id, "")
        if last == DEV:
            self.install_dev(app_id)
        elif last.startswith(VERSION):
            self.install_version(app_id, last.removeprefix(VERSION))
        elif view.resolved is None:
            self.check_updates(manual=True)
        elif view.installation is None or view.update_available:
            self.install(app_id)

    def last_was_test_build(self, app_id: str) -> bool:
        """The last install requested for ``app_id`` was a test build (its conflict dialog offers no « Reporter »)."""
        return self._last_action.get(app_id) == DEV

    def retry_after_conflict(self, app_id: str) -> None:
        """The application was open; run again the install that found it open (public update or test build)."""
        last = self._last_action.get(app_id, "")
        if last == DEV:
            self.install_dev(app_id)
        elif last.startswith(VERSION):
            self.install_version(app_id, last.removeprefix(VERSION))
        else:
            self.install(app_id)

    def postpone(self, app_id: str) -> None:
        view = self.views.get(app_id)
        if view and view.resolved:
            self._mark("postponed", app_id, view.resolved.version)
            self._set(view.with_(postponed_version=view.resolved.version))
            self.message.emit("info", f"Mise à jour de {view.app.display_name} reportée.")

    def busy(self) -> bool:
        return bool(self._tasks or self.launcher_download) or self._checking or self._cleaning

    def download_launcher_update(self) -> None:
        update = self.launcher_update
        if update is None or self.launcher_download or self.prepared_launcher or self._cleaning:
            return

        def ready(prepared: tuple[Path, tuple[str, ...]]) -> None:
            self.launcher_download = None
            self.prepared_launcher = prepared
            self.launcher_download_changed.emit()

        def failed(error: BaseException) -> None:
            self.launcher_download = None
            self.launcher_download_changed.emit()
            self.message.emit("error", f"Mise à jour de ReefKit impossible : {user_message(error)}")

        self.launcher_download = self.runner.start(
            lambda report, cancelled: prepare_update(update, self.installer, report, cancelled), ready, failed
        )
        self.launcher_download_changed.emit()

    def installing(self) -> list[str]:
        """Display names of the applications in the "install" stage, which cannot be interrupted.

        A running Inno Setup installer (``subprocess.run``) ignores cancellation, and a portable install is
        swapping folders: quitting then would leave the work running unseen or half done.
        """
        return [
            view.app.display_name
            for view in self.views.values()
            if view.task is not None and view.task.stage == "install"
        ]

    # --- developer access (test builds from private repositories) ----------------------------------------

    def _dev_state(self, app_id: str):
        return self.dev_snapshot.granted(app_id) if self.dev_snapshot else None

    def refresh_developer(self) -> None:
        """Re-check the GitHub session and, per configured repository, the permission and the test build."""
        if self.dev_refreshing:
            return
        self.dev_refreshing = True
        self.developer_changed.emit()
        developer, ids = self.developer, [app.id for app in self.catalog.visible]

        def work(report, cancelled):
            return developer.refresh(ids)

        def done(snapshot: DevSnapshot) -> None:
            self.dev_refreshing = False
            self._apply_dev_snapshot(snapshot)

        def failed(error: BaseException) -> None:
            self.dev_refreshing = False
            log.warning("developer.refresh_failed error=%s", type(error).__name__)
            self._apply_dev_snapshot(None)
            self.message.emit("error", "Vérification de l'accès développeur impossible.")

        self.runner.start(work, done, failed)

    def _apply_dev_snapshot(self, snapshot: DevSnapshot | None) -> None:
        self.dev_snapshot = snapshot
        for app_id, view in list(self.views.items()):
            self.views[app_id] = view.with_(dev=self._dev_state(app_id))
        self.developer_changed.emit()
        self.views_changed.emit()

    def connect_github(self) -> bool:
        """Open ``gh auth login`` in its own window; the developer then clicks "Rafraîchir"."""
        try:
            return self.developer.provider.start_login()
        except (DevAccessError, OSError) as error:
            log.warning("developer.login_failed error=%s", type(error).__name__)
            return False

    def install_dev(self, app_id: str) -> None:
        """Download and install the verified test build of ``app_id``.

        The window has already asked the developer to confirm. Here, in the worker, the session, the
        repository permission and the release are checked again with GitHub before anything is downloaded.
        """
        view = self.views.get(app_id)
        if view is None or not view.test_build or app_id in self._tasks:
            return
        if self._cleaning:  # the cleaning task empties Downloads\, where the test build would be downloaded
            self.message.emit("error", "Nettoyage du cache en cours : réessayez dans un instant.")
            return
        self._last_action[app_id] = DEV
        current = view.installation
        if current is not None and current.managed and self.installer.is_running(current.directory):
            self.running_conflict.emit(app_id)
            return
        app, installer, developer = view.app, self.installer, self.developer
        self._set(view.with_(task=TaskState("verify"), error=None))

        def work(report, cancelled):
            config, release = developer.prepare(app_id)
            resolved = _dev_resolved(app, release)
            fetch = developer.fetcher(config, release)
            if release.asset.kind == "installer":
                if app.installer is None:
                    raise InstallError("Le catalogue ne décrit pas l'installeur de cette application.")
                return installer.install_with_installer(
                    app, resolved, current, report, cancelled, fetch=fetch, channel=DEVELOPMENT
                )
            return installer.install_portable(
                app, resolved, current, report, cancelled, fetch=fetch, channel=DEVELOPMENT
            )

        task = self.runner.start(
            work,
            lambda record: self._on_installed(app_id, record, False),
            lambda error: self._on_install_failed(app_id, error),
            lambda progress: self._on_progress(app_id, progress),
        )
        self._tasks[app_id] = task

    # --- other actions ------------------------------------------------------------------------------

    def launch(self, app_id: str) -> None:
        view = self.views.get(app_id)
        if view is None or view.installation is None or view.app.is_tool:
            return
        try:
            launch(view.installation.executable)
        except LaunchError as error:
            self.message.emit("error", error.user_message)
            self._set(self._with_detection(view))
            return
        self.usage.launched(app_id)
        QTimer.singleShot(1500, self.scan_processes)  # show the close button without waiting for the timer

    # --- running instances ---------------------------------------------------------------------------

    def set_window_visible(self, visible: bool) -> None:
        """Scan often while the window can be seen, rarely otherwise; showing it again scans at once."""
        self._scan_timer.setInterval(PROCESS_SCAN_MS if visible else PROCESS_SCAN_HIDDEN_MS)
        if visible:
            self.scan_processes()

    def scan_processes(self) -> None:
        """Refresh ``instances`` from one process list, in a worker; never two scans at once."""
        if self._scanning:
            return
        self._scanning = True
        installations = {app_id: view.installation for app_id, view in self.views.items()}
        probe = self.process_probe

        def work(report, cancelled):
            return processes.instances(installations, probe.snapshot())

        def done(found: dict) -> None:
            self._scanning = False
            if found != self.instances:
                self.instances = found
                self.instances_changed.emit()

        def failed(error: BaseException) -> None:
            self._scanning = False
            log.warning("processes.scan_failed error=%s", type(error).__name__)

        self.runner.start(work, done, failed)

    def running_count(self, app_id: str) -> int:
        return len(self.instances.get(app_id, ()))

    def close_instances(self, app_id: str, force: bool = False, targets: list | None = None) -> bool:
        """Close every detected instance of ``app_id`` (the window asked the user first). Returns False if idle.

        The worker re-reads the process list first, so an instance that ended meanwhile is simply skipped and a
        reused PID is never touched.
        """
        targets = list(targets if targets is not None else self.instances.get(app_id, ()))
        if not targets or app_id in self._closing:
            return False
        self._closing.add(app_id)
        probe = self.process_probe

        def work(report, cancelled):
            if force:
                return processes.force_close(targets, probe)
            return processes.close_gracefully(targets, probe)

        def done(result: CloseResult) -> None:
            self._closing.discard(app_id)
            # The worker just re-checked the process list: reflect it before anyone reads ``instances``.
            remaining = tuple(result.remaining)
            if remaining:
                self.instances[app_id] = remaining
            else:
                self.instances.pop(app_id, None)
            self.instances_changed.emit()
            self.close_finished.emit(app_id, result, force)
            self.scan_processes()

        def failed(error: BaseException) -> None:
            self._closing.discard(app_id)
            self.message.emit("error", f"Fermeture impossible : {user_message(error)}")
            self.close_failed.emit(app_id)
            self.scan_processes()

        self.runner.start(work, done, failed)
        return True

    def closing(self, app_id: str) -> bool:
        return app_id in self._closing

    # --- uninstall -----------------------------------------------------------------------------------------

    def is_pc_copy(self, app_id: str) -> bool:
        """Isolated sandbox: the installation shown is the PC's own copy, which the sandbox never modifies."""
        view = self.views.get(app_id)
        return bool(view and view.installation is not None and view.installation == view.outside_sandbox)

    def uninstall_reason(self, app_id: str) -> str | None:
        view = self.views.get(app_id)
        if self.is_pc_copy(app_id):
            return (
                "Copie installée sur ce PC : le bac à sable ne la désinstalle jamais. "
                "Utilisez Lancer-ReefKit.bat pour la gérer."
            )
        return Uninstaller.support(view.installation if view else None)

    def uninstall(self, app_id: str) -> None:
        """Uninstall in a worker (the window confirmed). Running instances block it: never closed silently."""
        view = self.views.get(app_id)
        if view is None or view.installation is None or app_id in self._tasks:
            return
        reason = self.uninstall_reason(app_id)
        if self.is_pc_copy(app_id):
            self.message.emit("error", f"{view.app.display_name} : {reason}")  # never from the sandbox
            return
        if self.running_count(app_id):
            self.uninstall_blocked.emit(app_id)
            return
        app, current, uninstaller = view.app, view.installation, self.uninstaller

        def work(report, cancelled):
            return uninstaller.uninstall(app, current)

        def done(result: UninstallResult) -> None:
            self._tasks.pop(app_id, None)
            latest = self.views.get(app_id)
            if latest is not None:
                self._set(self._with_detection(latest.with_(task=None, error=None)))
            self.views_changed.emit()
            self.message.emit("info", f"{app.display_name} {result.message}")
            self.scan_processes()
            self.sync_start_menu()

        def failed(error: BaseException) -> None:
            self._tasks.pop(app_id, None)
            latest = self.views.get(app_id)
            if latest is not None:
                self._set(latest.with_(task=None))
            if isinstance(error, AppRunning):
                self.uninstall_blocked.emit(app_id)
                return
            self.message.emit("error", f"{app.display_name} : {user_message(error)}")

        self._set(view.with_(task=TaskState("uninstall"), error=None))
        self._tasks[app_id] = self.runner.start(work, done, failed)

    # --- Start menu ----------------------------------------------------------------------------------------

    def sync_start_menu(self) -> None:
        """Make ReefKit's Start menu folder list exactly the apps ReefKit launches (so Windows search finds them).

        One worker at a time, always from the latest state: a request that arrives meanwhile reruns afterwards.
        Installer-based and PC-detected apps are left out: their own installer already adds an entry.
        """
        if is_sandbox():  # a test copy never touches the real Start menu
            return
        if self._start_menu_busy:
            self._start_menu_again = True
            return
        wanted = {
            view.app.display_name: view.installation.executable
            for view in self.views.values()
            if view.installation
            and not view.app.is_tool  # a tool has nothing to launch from the Start menu
            and view.installation.kind in ("portable", "manual")
            and not self.is_pc_copy(view.app.id)
        }
        self._start_menu_busy = True

        def work(report, cancelled):
            for name, executable in wanted.items():
                try:
                    shortcuts.sync_start_menu_shortcut(name, executable)
                except shortcuts.ShortcutError as error:
                    log.warning("start_menu.failed app=%s error=%s", name, error)
            shortcuts.prune_start_menu(wanted)

        def finished(error: BaseException | None = None) -> None:
            if error:
                log.warning("start_menu.failed error=%s", error)
            self._start_menu_busy = False
            if self._start_menu_again:
                self._start_menu_again = False
                self.sync_start_menu()

        self.runner.start(work, lambda _result: finished(), finished)

    # --- desktop shortcut ----------------------------------------------------------------------------------

    def create_shortcut(self, app_id: str) -> None:
        """Create a desktop shortcut to the installed executable, in a worker (PowerShell takes a second)."""
        view = self.views.get(app_id)
        if view is None or view.installation is None or view.app.is_tool:
            return
        name, executable = view.app.display_name, view.installation.executable

        def work(report, cancelled):
            return shortcuts.create_desktop_shortcut(name, executable)

        self.runner.start(
            work,
            lambda path: self.message.emit("info", f"Raccourci « {name} » créé sur le bureau."),
            lambda error: self.message.emit("error", f"{name} : {user_message(error)}"),
        )

    # --- version history ----------------------------------------------------------------------------------

    def has_history(self, app_id: str) -> bool:
        view = self.views.get(app_id)
        return bool(view and view.app.repository)

    def cached_history(self, app_id: str) -> HistoryResult | None:
        view = self.views.get(app_id)
        return self.github.cached_history(view.app.repository) if view and view.app.repository else None

    def load_history(self, app_id: str) -> None:
        """Fetch the release history in a worker; ``history_loaded`` carries the result (cache when offline)."""
        view = self.views.get(app_id)
        if view is None or not view.app.repository:
            self.history_loaded.emit(app_id, HistoryResult([], False, None))
            return
        github, repository = self.github, view.app.repository
        self.runner.start(
            lambda report, cancelled: github.fetch_history(repository),
            lambda result: self.history_loaded.emit(app_id, result),
            lambda error: self.history_loaded.emit(app_id, HistoryResult([], False, None)),
        )

    # --- favourites -------------------------------------------------------------------------------------------

    def is_favorite(self, app_id: str) -> bool:
        return app_id in self.settings.favorites

    def set_favorite(self, app_id: str, favorite: bool) -> None:
        """Star or unstar an application, installed or not (the star survives an uninstall). Saved at once."""
        view = self.views.get(app_id)
        if view is None or self.is_favorite(app_id) == favorite:
            return
        if favorite:
            self.settings.favorites = [*self.settings.favorites, app_id]
        else:
            self.settings.favorites = [item for item in self.settings.favorites if item != app_id]
        self.save_settings()
        self._set(view.with_(favorite=favorite))
        self.favorites_changed.emit()

    def launchable_favorites(self) -> list[AppView]:
        """The favourites that can be launched right now, in the sidebar's order (the tray's « Lancer » menu).

        Installed, with a window of their own and an executable that is still on the disk; one with a task running
        (download, update, repair, rollback, uninstall) is left out, as its page offers no « Lancer » either.
        Computed when the menu opens, so nothing has to be kept in step.
        """
        found = []
        for app_id in self.app_order():
            view = self.views.get(app_id)
            if view is None or not view.favorite or view.installation is None or view.app.is_tool:
                continue
            if view.task is not None or not view.installation.executable.is_file():
                continue
            found.append(view)
        return found

    def toggle_favorite(self, app_id: str) -> None:
        self.set_favorite(app_id, not self.is_favorite(app_id))

    def set_favorites_first(self, enabled: bool) -> None:
        if self.settings.favorites_first != enabled:
            self.settings.favorites_first = enabled
            self.save_settings()
            self.favorites_changed.emit()

    # --- sidebar order --------------------------------------------------------------------------------------

    def library_views(self) -> list[AppView]:
        """The applications of the library and the sidebar: ReefKit Tools has its own entry and page."""
        return [view for view in self.views.values() if view.app.id != TOOL_ID]

    def _alphabetical_ids(self) -> list[str]:
        return [view.app.id for view in sorted(self.library_views(), key=lambda v: v.app.display_name.casefold())]

    def app_order(self) -> list[str]:
        """Sidebar order: installed applications first, then the others, each group alphabetical by default.

        Once the user drags icons, their saved order is used inside each group (new applications appended,
        removed ones ignored). An application that gets installed or uninstalled moves to the other group.
        """
        order = ordered_ids(self.settings.app_order, self._alphabetical_ids())
        installed = {app_id for app_id, view in self.views.items() if view.installed}
        return grouped_order(order, installed)

    def set_app_order(self, order: list[str]) -> None:
        clean = ordered_ids(order, self._alphabetical_ids())
        if clean != self.settings.app_order:
            self.settings.app_order = clean
            self.save_settings()
            self.order_changed.emit()

    def rollback(self, app_id: str) -> None:
        """Restore the previous portable version in a worker (process check and state write are blocking)."""
        view = self.views.get(app_id)
        if view is None or app_id in self._tasks:
            return
        app, current, installer = view.app, view.installation, self.installer

        def work(report, cancelled):
            return installer.rollback(app, current)

        def done(record: InstallRecord) -> None:
            self._tasks.pop(app_id, None)
            # The version the user just stepped back from is deferred, so the automatic install does not put it
            # back at the next check; a newer release is still offered and installed as usual. Stepping *up* (the
            # version left is older than the one restored) leaves what was deferred before as it is.
            replaced = record.previous.version if record.previous else None
            if replaced and versions.is_newer(replaced, record.version):
                self._mark("postponed", app_id, replaced)
            latest = self.views.get(app_id)
            if latest is not None:
                self._set(self._with_detection(latest.with_(error=None, task=None)))
            self.views_changed.emit()
            self.sync_start_menu()
            self.message.emit("info", f"{app.display_name} restaurée en version {record.version}.")

        def failed(error: BaseException) -> None:
            self._tasks.pop(app_id, None)
            latest = self.views.get(app_id)
            if latest is not None:
                self._set(latest.with_(task=None))
            self.message.emit("error", user_message(error))

        self._set(view.with_(task=TaskState("install"), error=None))
        self._tasks[app_id] = self.runner.start(work, done, failed)

    def previous_version(self, app_id: str) -> str | None:
        record = self.state.record(app_id)
        if record and record.kind == "portable" and record.previous and Path(record.previous.directory).is_dir():
            return record.previous.version or "précédente"
        return None

    def set_manual_executable(self, app_id: str, path: Path) -> str | None:
        view = self.views.get(app_id)
        if view is None:
            return "Application inconnue."
        problem = validate_manual_choice(view.app, path)
        if problem:
            return problem
        version = versions.normalize(self.probes.file_version(path))
        record = InstallRecord(
            "manual", str(path), version, str(path.parent), datetime.now().isoformat(timespec="seconds")
        )
        try:
            self.state.set_record(app_id, record)
        except OSError as error:
            log.error("state.save_failed app=%s error=%s", app_id, error)
            return "Le choix n'a pas pu être enregistré."
        self._mark("seen_notes", app_id, version)
        self._set(self._with_detection(view.with_(error=None)))
        self.views_changed.emit()
        self.sync_start_menu()
        return None

    def forget_manual(self, app_id: str) -> None:
        record = self.state.record(app_id)
        if record and record.kind == "manual":
            try:
                self.state.set_record(app_id, None)
            except OSError as error:
                log.error("state.save_failed app=%s error=%s", app_id, error)
                self.message.emit("error", "L'état de ReefKit n'a pas pu être enregistré.")
                return
            view = self.views[app_id]
            self._set(self._with_detection(view))
            self.views_changed.emit()
            self.sync_start_menu()

    def sync_news(self) -> None:
        """Record what is known without telling the user: everything on the first run, then a version learned for an
        application first seen without one. Nothing else: an application new to the catalogue keeps its blue dot."""
        state = self.state.state
        quiet = news.silent_updates(
            ((view.app, view.latest_version) for view in self.views.values()), state.news_seen, state.news_ready
        )
        if quiet or not state.news_ready:
            try:
                self.state.record_news(quiet)
            except OSError as error:
                log.error("state.save_failed news error=%s", error)

    def mark_news_seen(self, app_id: str) -> None:
        """The page of an application was opened: its blue dot goes away, and stays away after a restart."""
        view = self.views.get(app_id)
        if view is None:
            return
        current = news.token(view.latest_version, view.app.news)
        if self.state.state.news_seen.get(app_id) != current:
            self._mark("news_seen", app_id, current)
        if view.news:
            self._set(view.with_(news=""))
            self.views_changed.emit()

    def mark_notes_seen(self, app_id: str) -> None:
        view = self.views.get(app_id)
        if view and view.installation and view.installation.version:
            if self.state.state.seen_notes.get(app_id) != view.installation.version:
                self._mark("seen_notes", app_id, view.installation.version)
            if view.notes_unseen:
                self._set(view.with_(notes_unseen=False))
                self.views_changed.emit()

    # --- settings -------------------------------------------------------------------------------------

    def save_settings(self) -> None:
        """Save the settings; a write that fails (locked or full disk) is reported, never raised into the UI."""
        try:
            self.settings.save(self.paths.settings_file)
        except OSError as error:
            log.error("settings.save_failed error=%s", error)
            self.message.emit("error", "Les paramètres n'ont pas pu être enregistrés.")

    def _mark(self, mapping: str, app_id: str, version: str | None) -> None:
        """``state.mark`` from a GUI callback: a failed write is reported, never raised into the UI."""
        try:
            self.state.mark(mapping, app_id, version)
        except OSError as error:
            log.error("state.save_failed app=%s error=%s", app_id, error)
            self.message.emit("error", "L'état de ReefKit n'a pas pu être enregistré.")

    def set_remote_catalog(self, url: str) -> None:
        self.settings.remote_catalog_url = url.strip()
        self.save_settings()
        self._reload_catalog()
        self.check_updates(manual=False)

    def set_official_catalog(self, enabled: bool) -> None:
        self.settings.official_catalog = enabled
        self.save_settings()
        self._reload_catalog()
        if enabled:
            self.check_updates(manual=False)

    @staticmethod
    def startup_enabled() -> bool:
        entry = windows.get_run_entry(RUN_VALUE_NAME)
        return bool(entry) and not windows.startup_disabled_by_user(RUN_VALUE_NAME)

    @staticmethod
    def startup_disabled_by_user() -> bool:
        """The « start with Windows » entry exists but was turned off in the Task Manager."""
        return bool(windows.get_run_entry(RUN_VALUE_NAME)) and windows.startup_disabled_by_user(RUN_VALUE_NAME)

    @staticmethod
    def set_startup(enabled: bool) -> None:
        windows.set_run_entry(RUN_VALUE_NAME, startup_command() if enabled else None)
        log.info("settings.startup enabled=%s", enabled)

    def reset_settings(self) -> None:
        geometry = self.settings.window_geometry
        defaults = Settings.defaults()
        for name, value in vars(defaults).items():
            setattr(self.settings, name, value)
        self.settings.window_geometry = geometry
        self.save_settings()
        self.set_startup(False)
        self._reload_catalog()
        self.apply_periodic_setting()
        self.apply_media_settings()
        self.usage.enabled = self.settings.usage_statistics

    # --- mascot animations and sounds ---------------------------------------------------------------------

    def apply_media_settings(self) -> None:
        """Hand the saved choices to the effects (they are global to the launcher, see ``mascot_effects``)."""
        settings = self.settings
        set_playback(
            settings.mascot_animations, settings.sound_effects, settings.sound_volume, self.paths.cache / "sounds"
        )

    def set_media_settings(
        self, *, animations: bool | None = None, sounds: bool | None = None, volume: int | None = None
    ) -> None:
        """Change what is given (the others stay), save, and apply at once: nothing waits for a restart."""
        settings = self.settings
        if animations is not None:
            settings.mascot_animations = animations
        if sounds is not None:
            settings.sound_effects = sounds
        if volume is not None:
            settings.sound_volume = max(0, min(100, int(volume)))
        self.save_settings()
        self.apply_media_settings()

    def reset_media_settings(self) -> None:
        defaults = Settings.defaults()
        self.set_media_settings(
            animations=defaults.mascot_animations, sounds=defaults.sound_effects, volume=defaults.sound_volume
        )

    @staticmethod
    def play_test_sound() -> None:
        """A short sound at the chosen volume, to set it by ear (silent when the sounds are off)."""
        play_sound(TEST_SOUND)

    # --- export and import of the preferences ---------------------------------------------------------

    def _preferences_scope(self) -> preferences.Scope:
        """What a preferences file may mention: never the hidden applications this user unlocked nor the variants a
        code unlocked. The automatic backup before an import uses it too: it is a file in the export format, and
        one a user could be asked to send."""
        views = self.library_views()
        public = {app.id for app in self._public.applications}
        private = [view.app.id for view in views if view.app.id not in public]

        def variants(app_id: str) -> dict[str, str]:
            view = self.views.get(app_id)
            found = mascots.variants(view.app, self.secrets, ()) if view else []
            return {variant.id: variant.name for variant in found}

        return preferences.Scope(
            {view.app.id: view.app.display_name for view in views}, variants, private, self._alphabetical_ids()
        )

    def export_preferences(self, path: Path) -> str | None:
        """Write the shareable preferences to ``path``; ``None`` on success, else a message for the user."""
        document = preferences.build_export(
            self.settings, self.state.state.mascots, self._preferences_scope(), version=__version__, today=date.today()
        )
        own = (self.paths.settings_file, self.paths.state_file, self.paths.usage_file, self.paths.developer_file)
        if any(path.resolve() == item.resolve() for item in own):
            return "Ce fichier est un fichier de ReefKit lui-même : choisissez un autre emplacement."
        try:
            write_json_atomic(path, document)
        except OSError as error:
            log.error("preferences.export_failed error=%s", error)
            return f"Le fichier n'a pas pu être écrit : {error.strerror or error}."
        log.info("preferences.exported")
        return None

    def prepare_import(self, path: Path) -> preferences.ImportPlan:
        """Read and check a preferences file and say what importing it would change; nothing is modified.
        Raises ``PreferencesError`` with a message for the user."""
        document = preferences.read_document(path)
        return preferences.plan_import(document, self.settings, self.state.state.mascots, self._preferences_scope())

    def apply_import(self, plan: preferences.ImportPlan) -> str | None:
        """Apply a confirmed plan after saving the current preferences in ``backups/``; ``None`` on success.

        The plan only holds values that were validated against what this launcher offers. If a write fails,
        the previous preferences are restored and nothing is left half done."""
        backup = preferences.build_export(
            self.settings,
            self.state.state.mascots,
            self._preferences_scope(),
            version=__version__,
            today=date.today(),
        )
        try:
            preferences.write_backup(self.paths.home / preferences.BACKUP_FOLDER, backup, datetime.now())
        except OSError as error:
            log.error("preferences.backup_failed error=%s", error)
            return "La sauvegarde automatique de vos paramètres actuels a échoué : rien n'a été modifié."
        before = dataclasses.replace(self.settings)
        before.favorites, before.app_order = list(self.settings.favorites), list(self.settings.app_order)
        try:
            for name, value in plan.settings.items():
                setattr(self.settings, name, value)
            self.settings.save(self.paths.settings_file)
            if plan.mascots:
                self.state.choose_mascots(dict(plan.mascots))
        except OSError as error:
            log.error("preferences.import_failed error=%s", error)
            for name in plan.settings:
                setattr(self.settings, name, getattr(before, name))
            with contextlib.suppress(OSError):
                self.settings.save(self.paths.settings_file)
            return "L'import a échoué : vos paramètres précédents ont été rétablis."
        self._after_import(plan)
        log.info("preferences.imported settings=%d mascots=%d", len(plan.settings), len(plan.mascots))
        return None

    def _after_import(self, plan: preferences.ImportPlan) -> None:
        """Bring the running launcher in line with the preferences just imported."""
        names = set(plan.settings)
        for app_id, view in list(self.views.items()):
            favorite = self.is_favorite(app_id)
            mascot = self.mascot_of(view.app)
            if favorite != view.favorite or mascot != view.mascot:
                self._set(view.with_(favorite=favorite, mascot=mascot))
        if "check_updates_automatically" in names:
            self.apply_periodic_setting()
        if names & {"mascot_animations", "sound_effects", "sound_volume"}:
            self.apply_media_settings()
        if "usage_statistics" in names:
            self.usage.enabled = self.settings.usage_statistics
        if "official_catalog" in names:
            self._reload_catalog()
        self.views_changed.emit()
        self.favorites_changed.emit()
        self.order_changed.emit()

    # --- cache -----------------------------------------------------------------------------------------

    def refresh_cache_usage(self) -> None:
        """Measure the cache in a worker (it walks folders); ``cache_changed`` follows."""
        if self._cleaning:
            return
        if self._measuring:
            self._measure_again = True
            return
        self._measuring = True
        paths = self.paths

        def work(report, cancelled):
            return cache.measure(paths)

        def ended() -> None:
            self._measuring = False
            again, self._measure_again = self._measure_again, False
            if again:
                self.refresh_cache_usage()
            else:
                self.cache_changed.emit()

        def done(usage: list[cache.Usage]) -> None:
            self.cache_usage = usage
            self.cache_unmeasurable = False
            ended()

        def failed(error: BaseException) -> None:
            log.warning("cache.measure_failed error=%s", error)
            self.cache_unmeasurable = self.cache_usage is None
            ended()

        self.runner.start(work, done, failed)

    def clean_cache(self, only: Collection[str] | None = None) -> None:
        """Give the cache back (the categories of ``only``, default all), without blocking the window.

        See ``core/cache`` for what is never removed. Nothing is cleared during a check, a download or an
        installation: those are using these folders."""
        if self._cleaning:
            self.message.emit("info", "Nettoyage du cache déjà en cours.")
            return
        if self.busy() or self.prepared_launcher:
            self.message.emit(
                "error", "Nettoyage impossible pendant une vérification, un téléchargement ou une installation."
            )
            return
        paths = self.paths
        self._cleaning = True

        def work(report, cancelled):
            return cache.clear(paths, only, cancelled)

        def done(result: cache.Cleared) -> None:
            from reefkit_launcher.core.library import human_size

            self._cleaning = False
            text = f"Cache vidé : {human_size(result.freed) if result.freed else '0 o'} libérés."
            if result.skipped:
                text += f" {result.skipped} fichier(s) en cours d'utilisation conservé(s)."
            self._after_cache_cleared(only)
            self.message.emit("info", text)
            self.refresh_cache_usage()

        def failed(error: BaseException) -> None:
            self._cleaning = False
            self.message.emit("error", user_message(error))
            self.refresh_cache_usage()  # part of it may have been cleared before the failure

        self.runner.start(work, done, failed)

    def _after_cache_cleared(self, only: Collection[str] | None) -> None:
        """Make the running launcher match the emptied cache, and fetch again at once if it is allowed to check."""
        wanted = {category.id for category in cache.CATEGORIES} if only is None else set(only)
        if wanted & {cache.IMAGES.id, cache.MEDIA.id}:
            self._reload_catalog()  # offline: the last valid catalogue stays, pictures fall back to the bundled ones
        elif cache.RELEASES.id in wanted:
            self.rebuild_views()
        if wanted & {cache.RELEASES.id, cache.IMAGES.id, cache.MEDIA.id} and self.settings.check_updates_automatically:
            self.check_updates(manual=False)

    # --- usage statistics ----------------------------------------------------------------------------------

    def _mascot_clicked(self) -> None:
        self.usage.count("mascot_clicks")

    def _mascot_animated(self) -> None:
        self.usage.count("animations")

    def usage_snapshot(self) -> Snapshot:
        return self.usage.snapshot()

    def set_usage_enabled(self, enabled: bool) -> None:
        """Start or stop counting (what was counted stays until it is reset)."""
        self.settings.usage_statistics = enabled
        self.save_settings()
        self.usage.enabled = enabled

    def reset_usage(self) -> bool:
        """Zero the counters only: the settings, the unlocks and the installations are not touched."""
        done = self.usage.reset()
        if not done:
            self.message.emit("error", "Les compteurs n'ont pas pu être réinitialisés.")
        return done

    def shutdown(self) -> None:
        self._timer.stop()
        self._scan_timer.stop()
        self._usage_timer.stop()
        if self._counting_mascots:  # shutdown may run twice (a test, a window closed again)
            self._counting_mascots = False
            hub.clicked.disconnect(self._mascot_clicked)
            hub.animated.disconnect(self._mascot_animated)
        self.runner.cancel_all()
        # Every runner task counts (assistants, uninstall...) except the two that only read: a check, a scan.
        network_only = self.runner.active() <= int(self._checking) + int(self._scanning)
        complete = self.runner.wait(SHUTDOWN_WAIT_MS if network_only else SHUTDOWN_TASKS_WAIT_MS)
        # Only a blocked network read may be abandoned: anything that writes (uninstall, restore...) is waited for.
        self.abandoned_tasks = network_only and not complete
        self.usage.flush()  # last: whatever the tasks above still counted is written too


def _dev_resolved(app: AppEntry, release: DevRelease) -> ResolvedRelease:
    """Describe a verified test build with the installer's own types (no URL: the fetcher downloads it)."""
    asset = AssetInfo(release.asset.name, release.asset.size, "", release.asset.sha256)
    info = ReleaseInfo(
        tag=release.tag,
        version=release.version,
        name=release.name,
        body=release.body,
        published_at=release.published_at,
        html_url=release.html_url,
        prerelease=release.prerelease,
        assets=(asset,),
    )
    portable = asset if release.asset.kind == "portable" else None
    setup = asset if release.asset.kind == "installer" else None
    return ResolvedRelease(info, portable, setup, None, app.executable_relative_path, "none", legacy=False)


__all__ = ["Controller", "Status"]
