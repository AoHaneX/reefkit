"""Install, update and restore applications (portable ZIP or Inno Setup installer).

Portable layout, per application::

    Apps/<id>/versions/<X.Y.Z>/...      one folder per installed version (current + one previous)
    Apps/<id>/.staging-<random>/         extraction in progress, promoted by an atomic rename

User data never lives in these folders (release convention 1), so replacing a version cannot touch it.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from reefkit_launcher.core import archive, stable_path, versions, windows
from reefkit_launcher.core.catalog import AppEntry
from reefkit_launcher.core.detection import Installation, Probes, detect
from reefkit_launcher.core.downloader import (
    Downloader,
    DownloadError,
    DownloadRequest,
    IntegrityError,
    ensure_free_space,
)
from reefkit_launcher.core.github import AssetInfo
from reefkit_launcher.core.http import NetworkError, Transport
from reefkit_launcher.core.resolver import ResolvedRelease, hashes_from_release_notes, parse_checksums_file
from reefkit_launcher.core.storage import STABLE, InstallRecord, PreviousVersion, StateStore

log = logging.getLogger(__name__)

INSTALLER_TIMEOUT = 30 * 60
MAX_TEXT_ASSET = 1024 * 1024
# Inno Setup exit codes (https://jrsoftware.org/ishelp/topic_setupexitcodes.htm)
INNO_EXIT_CODES = {
    1: "l'installeur n'a pas pu démarrer",
    2: "installation annulée avant son début",
    3: "erreur fatale pendant la préparation",
    4: "erreur fatale pendant l'installation",
    5: "installation annulée par l'utilisateur",
    6: "l'installeur a été interrompu",
    7: "la préparation de l'installation a échoué",
    8: "la préparation a échoué : redémarrage de Windows nécessaire",
}
ERROR_ELEVATION_REQUIRED = 740


class InstallError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.user_message = message


class InstallCancelled(InstallError):
    """The user cancelled the operation; the interface reports it as a cancellation, not as an error."""

    def __init__(self, message: str = "Installation annulée.") -> None:
        super().__init__(message)


class AppBusy(InstallError):
    """Another operation already runs on this application."""


class VersionUnavailable(InstallError):
    """The exact version cannot be fetched again (release removed, no matching file, nothing to verify it with)."""

    def __init__(self, version: str) -> None:
        super().__init__(f"La version {version} n'est plus disponible en téléchargement vérifiable.")
        self.version = version


class AppRunning(InstallError):
    def __init__(self, processes: list[Path]) -> None:
        super().__init__("L'application est en cours d'utilisation. Fermez-la, puis réessayez.")
        self.processes = processes


@dataclass(frozen=True)
class Progress:
    stage: str  # download | verify | extract | install | done
    done: int = 0
    total: int = 0


@dataclass(frozen=True)
class RepairResult:
    """What a repair found and did. ``compared`` is 0 for an Inno Setup copy: its files are not compared one by one."""

    version: str
    method: str  # files | installer
    compared: int = 0
    damaged: int = 0
    repaired: bool = False

    def describe(self, name: str) -> str:
        """The result in plain words; it never claims more than was done."""
        if self.method == "installer":
            return f"{name} {self.version} réinstallée avec son installeur officiel (fichiers non comparés un à un)."
        if self.repaired:
            return f"{name} {self.version} réparée : {self.damaged} fichier(s) sur {self.compared} remplacé(s)."
        return f"{name} {self.version} : les {self.compared} fichiers sont conformes au paquet officiel."


def _keep_added_files(old: Path, new: Path) -> None:
    """Carry what the user added to a version folder (a config file next to the exe) into its replacement.

    A repair swaps whole folders; without this, anything the official package does not contain would be lost with the
    old folder. A hard link costs nothing and survives the later deletion of the old folder; a copy is the fallback.
    Links and junctions are never followed.
    """
    try:
        for folder, names, files in os.walk(old):
            names[:] = [n for n in names if not _is_link(Path(folder, n))]
            for name in files:
                source = Path(folder, name)
                destination = new / source.relative_to(old)
                if destination.exists() or destination.is_symlink() or _is_link(source):
                    continue
                try:
                    destination.parent.mkdir(parents=True, exist_ok=True)
                except FileExistsError:
                    continue  # the package has a file where the user made a folder: the official one wins
                try:
                    os.link(source, destination)
                except OSError:
                    shutil.copy2(source, destination)
    except OSError as error:
        raise InstallError(f"Impossible de conserver vos fichiers ajoutés ({error}). Rien n'a été modifié.") from error


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


ProgressCallback = Callable[[Progress], None]
# Supplies the verified package of an asset (path of a file the installer may delete afterwards). The public
# channel downloads from github.com; developer builds are fetched through GitHub CLI (see devaccess).
PackageFetcher = Callable[[AssetInfo, ProgressCallback, Callable[[], bool]], Path]


class InstallManager:
    def __init__(
        self,
        apps_root: Path,
        downloads: Path,
        logs: Path,
        transport: Transport,
        state: StateStore,
        probes: Probes | None = None,
        running: Callable[[Path], list[Path]] = windows.processes_in,
        run_process: Callable[..., subprocess.CompletedProcess] = subprocess.run,
        bin_root: Path | None = None,
    ) -> None:
        self.bin_root = bin_root
        self.apps_root = apps_root
        self.downloads = downloads
        self.logs = logs
        self.transport = transport
        self.state = state
        self.probes = probes or Probes()
        self.running = running
        self.run_process = run_process
        self.downloader = Downloader(transport, downloads)
        self._busy: set[str] = set()
        self._lock = threading.Lock()

    # --- helpers -----------------------------------------------------------------------------------

    def _acquire(self, app_id: str) -> None:
        with self._lock:
            if app_id in self._busy:
                raise AppBusy("Une opération est déjà en cours pour cette application.")
            self._busy.add(app_id)

    def _release(self, app_id: str) -> None:
        with self._lock:
            self._busy.discard(app_id)

    def is_busy(self, app_id: str) -> bool:
        with self._lock:
            return app_id in self._busy

    def versions_dir(self, app_id: str) -> Path:
        return self.apps_root / app_id / "versions"

    def ensure_not_running(self, installation: Installation | None) -> None:
        if installation is None:
            return
        try:
            busy = self.running(installation.directory)
        except windows.ProcessListUnavailable as error:
            # Unknown is treated as "open": never replace files an application may be using.
            raise InstallError(
                "Impossible de vérifier si l'application est ouverte : opération reportée. Réessayez."
            ) from error
        if busy:
            raise AppRunning(busy)

    def is_running(self, directory: Path) -> bool:
        """``True`` when an executable of ``directory`` runs, or when Windows cannot tell (fail closed)."""
        try:
            return bool(self.running(directory))
        except windows.ProcessListUnavailable:
            log.warning("install.process_check_failed folder=%s", directory.name)
            return True

    def _fetch_text(self, asset: AssetInfo) -> str:
        """Small text asset (SHA256SUMS.txt), verified against GitHub's digest when present."""
        try:
            response = self.transport.get(asset.download_url, {"Accept": "application/octet-stream"})
        except NetworkError as error:
            raise DownloadError(f"empreintes inaccessibles : {error}") from error
        try:
            if response.status != 200:
                raise DownloadError(f"{asset.name} : HTTP {response.status}")
            body = response.read(limit=MAX_TEXT_ASSET)
        finally:
            response.close()
        if len(body) > MAX_TEXT_ASSET:
            raise IntegrityError(f"{asset.name} anormalement volumineux")
        if asset.sha256 and hashlib.sha256(body).hexdigest() != asset.sha256:
            raise IntegrityError(f"{asset.name} ne correspond pas à son empreinte GitHub")
        return body.decode("utf-8", errors="replace")

    def expected_sha256(self, resolved: ResolvedRelease, asset: AssetInfo) -> str:
        """Every trusted hash source must agree; at least one is required."""
        sources: dict[str, str] = {}
        if asset.sha256:
            sources["GitHub"] = asset.sha256
        if resolved.integrity == "checksums-file" and resolved.checksums is not None:
            sums = parse_checksums_file(self._fetch_text(resolved.checksums))
            if asset.name not in sums:
                raise IntegrityError(f"{asset.name} absent de {resolved.checksums.name}")
            sources[resolved.checksums.name] = sums[asset.name]
        elif resolved.integrity == "release-notes":
            noted = hashes_from_release_notes(resolved.release.body, asset.name)
            if noted:
                sources["notes de version"] = noted
        values = set(sources.values())
        if not values:
            raise IntegrityError("Aucune empreinte SHA-256 de confiance : installation refusée.")
        if len(values) > 1:
            raise IntegrityError(f"Empreintes contradictoires ({', '.join(sources)}) : installation refusée.")
        return values.pop()

    def download_release_asset(
        self, resolved: ResolvedRelease, asset: AssetInfo, progress: ProgressCallback, cancelled: Callable[[], bool]
    ) -> Path:
        progress(Progress("verify"))
        sha = self.expected_sha256(resolved, asset)
        request = DownloadRequest(asset.download_url, asset.name, asset.size, sha)
        return self.downloader.download(
            request, lambda done, total: progress(Progress("download", done, total)), cancelled
        )

    # --- portable ----------------------------------------------------------------------------------

    def install_portable(
        self,
        app: AppEntry,
        resolved: ResolvedRelease,
        current: Installation | None,
        progress: ProgressCallback = lambda _p: None,
        cancelled: Callable[[], bool] = lambda: False,
        fetch: PackageFetcher | None = None,
        channel: str = STABLE,
    ) -> InstallRecord:
        asset = resolved.portable
        if asset is None:
            raise InstallError("Aucune archive portable dans cette release.")
        self._acquire(app.id)
        package: Path | None = None
        staging: Path | None = None
        try:
            # A tool's old version may stay open (an assistant keeps its server running): the new one is a new folder.
            if current is not None and current.kind == "portable" and not app.is_tool:
                self.ensure_not_running(current)
            root = self.versions_dir(app.id)
            ensure_free_space(self.apps_root, asset.size * 3)
            if fetch is not None:
                package = fetch(asset, progress, cancelled)
            else:
                package = self.download_release_asset(resolved, asset, progress, cancelled)

            progress(Progress("extract"))
            root.mkdir(parents=True, exist_ok=True)
            staging = Path(tempfile.mkdtemp(prefix=".staging-", dir=root.parent))
            staging.rmdir()  # archive.extract creates it and removes it on failure
            try:
                archive.extract(package, staging, cancelled, lambda d, t: progress(Progress("extract", d, t)))
            except archive.UnsafeArchive as error:
                raise InstallError(f"Archive refusée : {error}") from error
            except InterruptedError as error:
                raise InstallCancelled() from error
            exe = staging / resolved.executable_relative_path
            if not exe.is_file():
                raise InstallError(f"{resolved.executable_relative_path} introuvable dans l'archive.")

            progress(Progress("install"))
            target = root / resolved.version
            displaced: Path | None = None
            if target.exists():  # reinstalling the same version (repair): keep it until the swap succeeds
                if current is not None and current.directory.resolve() == target.resolve():
                    self.ensure_not_running(current)
                displaced = root / f"{resolved.version}.old-{datetime.now():%Y%m%d%H%M%S}"
                _keep_added_files(target, staging)  # before anything moves: a failure here changes nothing
                target.replace(displaced)
            try:
                staging.replace(target)
            except OSError:
                if displaced is not None:
                    displaced.replace(target)
                raise
            staging = None

            previous = None
            if current is not None and current.kind == "portable" and current.directory.resolve() != target.resolve():
                old = self.state.record(app.id)
                previous = PreviousVersion(current.version, str(current.directory), old.channel if old else STABLE)
            if previous is None:
                previous = self._kept_previous(app.id, target)
            record = InstallRecord(
                kind="portable",
                executable=str(target / resolved.executable_relative_path),
                version=resolved.version,
                directory=str(target),
                installed_at=datetime.now().isoformat(timespec="seconds"),
                previous=previous,
                channel=channel,
            )
            self.state.set_record(app.id, record)
            self.sync_stable_path(app, record)
            if displaced is not None:
                shutil.rmtree(displaced, ignore_errors=True)
            self._prune(app.id, record)
            progress(Progress("done"))
            log.info(
                "install.portable app=%s version=%s legacy=%s channel=%s",
                app.id,
                resolved.version,
                resolved.legacy,
                channel,
            )
            return record
        except PermissionError as error:
            raise InstallError(f"Accès refusé : {error.filename or error}") from error
        finally:
            if staging is not None:
                shutil.rmtree(staging, ignore_errors=True)
            if package is not None:
                package.unlink(missing_ok=True)
            self._release(app.id)

    def repair(
        self,
        app: AppEntry,
        current: Installation | None,
        resolved: ResolvedRelease,
        progress: ProgressCallback = lambda _p: None,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> RepairResult:
        """Put an installation back to the official files of its own version, leaving user data alone.

        Only a copy ReefKit manages, on the public channel, and only the same version as the release given. A
        portable copy is compared file by file with the official archive (downloaded and verified first) and is
        only replaced if something is missing or different, through the usual swap that keeps the old folder
        until the new one is in place. An Inno Setup copy has no per-file reference: its official installer of
        that version is run again over it, which is what the installer does for an update.
        """
        if current is None or not current.managed or current.development:
            raise InstallError("Cette installation n'est pas gérée par ReefKit : elle ne peut pas être réparée ici.")
        installed = versions.parse(current.version)
        if installed is None or installed != versions.parse(resolved.version):
            raise InstallError("La version installée n'est pas celle de la release proposée.")
        if current.kind == "installer":
            self.install_with_installer(app, resolved, current, progress, cancelled)
            return RepairResult(resolved.version, "installer", repaired=True)
        asset = resolved.portable
        if asset is None:
            raise VersionUnavailable(resolved.version)
        if not current.directory.resolve().is_relative_to(self.versions_dir(app.id).resolve()):
            raise InstallError("L'installation n'est pas dans le dossier de ReefKit : réparation refusée.")
        if not app.is_tool:
            self.ensure_not_running(current)
        self._acquire(app.id)
        package: Path | None = None
        keep = False  # the package is the replacement when something is damaged, rubbish otherwise
        try:
            ensure_free_space(self.apps_root, asset.size * 3)
            package = self.download_release_asset(resolved, asset, progress, cancelled)
            progress(Progress("compare"))
            try:
                compared, different = archive.differences(
                    package, current.directory, cancelled, lambda d, t: progress(Progress("compare", d, t))
                )
            except archive.UnsafeArchive as error:
                raise InstallError(f"Archive refusée : {error}") from error
            except InterruptedError as error:
                raise InstallCancelled() from error
            if not different:
                progress(Progress("done"))
                log.info("repair.intact app=%s version=%s files=%d", app.id, resolved.version, compared)
                return RepairResult(resolved.version, "files", compared)
            keep = True
        finally:
            self._release(app.id)
            if package is not None and not keep:
                package.unlink(missing_ok=True)
        try:  # the usual swap: the damaged folder is only removed once the new one is in place
            self.install_portable(app, resolved, current, progress, cancelled, fetch=lambda *_: package)
        finally:
            package.unlink(missing_ok=True)
        log.info("repair.done app=%s version=%s damaged=%d of %d", app.id, resolved.version, len(different), compared)
        return RepairResult(resolved.version, "files", compared, len(different), repaired=True)

    def sync_stable_path(self, app: AppEntry, record: InstallRecord) -> None:
        """Point a tool's stable launch point at the version just made current."""
        if app.is_tool and self.bin_root is not None and record.kind == "portable":
            stable_path.point(self.bin_root, app.id, Path(record.directory))

    def _kept_previous(self, app_id: str, target: Path) -> PreviousVersion | None:
        """The restorable version already recorded, when reinstalling without a current portable copy.

        Reinstalling after the current executable vanished (or repairing the same version) must not make
        ``_prune`` delete the folder that "Restaurer" still points to.
        """
        old = self.state.record(app_id)
        if old is None or old.kind != "portable" or old.previous is None:
            return None
        folder = Path(old.previous.directory)
        if not folder.is_dir() or folder.resolve() == target.resolve():
            return None
        return old.previous

    def _prune(self, app_id: str, record: InstallRecord) -> None:
        """Keep the current and the previous version folders only."""
        keep = {Path(record.directory).resolve()}
        if record.previous:
            keep.add(Path(record.previous.directory).resolve())
        root = self.versions_dir(app_id)
        for folder in root.iterdir() if root.is_dir() else []:
            if folder.is_dir() and folder.resolve() not in keep:
                if self.is_running(folder):
                    continue
                shutil.rmtree(folder, ignore_errors=True)
                log.info("install.pruned app=%s folder=%s", app_id, folder.name)

    def rollback(self, app: AppEntry, current: Installation | None) -> InstallRecord:
        """Make the previous portable version current again; the replaced one becomes "previous"."""
        record = self.state.record(app.id)
        if record is None or record.kind != "portable" or record.previous is None:
            raise InstallError("Aucune version précédente à restaurer.")
        previous_dir = Path(record.previous.directory)
        exe = previous_dir / Path(record.executable).relative_to(record.directory)
        if not exe.is_file():
            exe = previous_dir / app.executable_relative_path
        if not exe.is_file():
            raise InstallError("La version précédente n'est plus présente sur le disque.")
        self._acquire(app.id)
        try:
            if not app.is_tool:
                self.ensure_not_running(current)
            restored = InstallRecord(
                kind="portable",
                executable=str(exe),
                version=record.previous.version,
                directory=str(previous_dir),
                installed_at=datetime.now().isoformat(timespec="seconds"),
                previous=PreviousVersion(record.version, record.directory, record.channel),
                channel=record.previous.channel,
            )
            self.state.set_record(app.id, restored)
            self.sync_stable_path(app, restored)
            log.info("install.rollback app=%s from=%s to=%s", app.id, record.version, restored.version)
            return restored
        finally:
            self._release(app.id)

    # --- Inno Setup installer -------------------------------------------------------------------------

    def install_with_installer(
        self,
        app: AppEntry,
        resolved: ResolvedRelease,
        current: Installation | None,
        progress: ProgressCallback = lambda _p: None,
        cancelled: Callable[[], bool] = lambda: False,
        fetch: PackageFetcher | None = None,
        channel: str = STABLE,
    ) -> InstallRecord:
        """Run a verified Inno Setup installer with the catalogue's arguments, then detect the result."""
        if app.installer is None or app.installer.technology != "inno-setup" or resolved.installer is None:
            raise InstallError("Aucun installeur Windows pris en charge pour cette application.")
        if not self.probes.include_system:
            raise InstallError(
                "Bac à sable isolé : l'installeur Windows agirait sur le vrai profil, il n'est pas lancé."
            )
        self._acquire(app.id)
        package: Path | None = None
        try:
            self.ensure_not_running(current)
            if fetch is not None:
                package = fetch(resolved.installer, progress, cancelled)
            else:
                package = self.download_release_asset(resolved, resolved.installer, progress, cancelled)
            if cancelled():
                raise InstallCancelled()
            progress(Progress("install"))
            self.logs.mkdir(parents=True, exist_ok=True)
            setup_log = self.logs / f"{app.id}-setup-{resolved.version}.log"
            command = [str(package), *app.installer.silent_arguments, f"/LOG={setup_log}"]
            log.info("install.setup app=%s version=%s args=%s", app.id, resolved.version, command[1:])
            try:
                result = self.run_process(command, timeout=INSTALLER_TIMEOUT, check=False)
            except OSError as error:
                if getattr(error, "winerror", None) == ERROR_ELEVATION_REQUIRED:
                    raise InstallError(
                        "L'installeur demande des droits d'administrateur : installation annulée."
                    ) from error
                raise InstallError(f"Impossible de lancer l'installeur : {error}") from error
            except subprocess.TimeoutExpired as error:
                raise InstallError("L'installeur ne répond plus.") from error
            if result.returncode != 0:
                reason = INNO_EXIT_CODES.get(result.returncode, f"code {result.returncode}")
                raise InstallError(f"Échec de l'installeur : {reason}. Journal : {setup_log}")
            found = detect(app, None, self.probes)
            if found is None or found.kind != "installer":
                raise InstallError("Installation terminée, mais l'application est introuvable.")
            record = InstallRecord(
                kind="installer",
                executable=str(found.executable),
                version=resolved.version if channel != STABLE else found.version or resolved.version,
                directory=str(found.directory),
                installed_at=datetime.now().isoformat(timespec="seconds"),
                channel=channel,
            )
            self.state.set_record(app.id, record)
            progress(Progress("done"))
            return record
        finally:
            if package is not None:
                package.unlink(missing_ok=True)
            self._release(app.id)

    # --- entry point ---------------------------------------------------------------------------------

    def choose_method(self, app: AppEntry, current: Installation | None) -> str:
        """Keep an existing Inno Setup install on its installer; otherwise the catalogue's preference.

        An isolated sandbox always installs a portable copy: an Inno Setup installer would write to the
        real %LOCALAPPDATA%\\Programs and registry, whatever REEFKIT_HOME says.
        """
        if not self.probes.include_system:
            return "portable"
        if current is not None and current.kind == "installer" and "installer" in app.install_types:
            return "installer"
        return app.preferred_install

    def install(
        self,
        app: AppEntry,
        resolved: ResolvedRelease,
        current: Installation | None,
        progress: ProgressCallback = lambda _p: None,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> InstallRecord:
        method = self.choose_method(app, current)
        if method == "installer":
            return self.install_with_installer(app, resolved, current, progress, cancelled)
        return self.install_portable(app, resolved, current, progress, cancelled)
