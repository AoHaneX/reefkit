"""Uninstall applications the launcher manages, the way they were installed (no Qt).

* Portable copy (``Apps/<id>/``, installed by ReefKit): the folder is checked to be exactly
  ``<apps root>/<id>`` (no link, no junction, nothing outside), moved aside in one atomic rename (so a
  locked file leaves everything in place), then deleted. User data lives elsewhere and is never touched.
* Inno Setup installation: the application's own uninstaller (``unins000.exe``) is run silently, only if it
  sits in the detected installation folder and is the one named by the uninstall key of the catalogue's AppId.
  Silent mode keeps the default answers, so optional "delete my data" questions are answered "no".
* Manual or merely detected installations are not ReefKit's to remove: the user is told how instead.
"""

from __future__ import annotations

import logging
import os
import re
import shlex
import shutil
import stat
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from reefkit_launcher.core import stable_path, windows
from reefkit_launcher.core.catalog import AppEntry
from reefkit_launcher.core.detection import Installation, Probes
from reefkit_launcher.core.installer import AppRunning, InstallError
from reefkit_launcher.core.storage import StateStore

log = logging.getLogger(__name__)

INNO_UNINSTALLER = re.compile(r"^unins\d{3}\.exe$", re.IGNORECASE)
INNO_SILENT = ("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART")
UNINSTALL_WAIT = 180.0  # the Inno uninstaller re-launches itself from %TEMP%: poll until it is done
TRASH_PREFIX = ".trash-"


class UninstallUnsupported(InstallError):
    """ReefKit did not install this copy and has no trustworthy way to remove it."""


@dataclass(frozen=True)
class UninstallResult:
    app_id: str
    kind: str
    leftovers: bool = False  # some files were locked; they are removed at the next start

    @property
    def message(self) -> str:
        if self.leftovers:
            return "désinstallée. Quelques fichiers verrouillés seront supprimés au prochain démarrage de ReefKit."
        return "désinstallée."


def _plain_directory(path: Path) -> bool:
    """A real folder: not a symbolic link nor a junction (both could point anywhere)."""
    is_junction = getattr(path, "is_junction", lambda: False)
    return path.is_dir() and not path.is_symlink() and not is_junction()


def _inside(child: Path, parent: Path) -> bool:
    child_key = os.path.normcase(str(child.resolve()))
    parent_key = os.path.normcase(str(parent.resolve()))
    return child_key == parent_key or child_key.startswith(parent_key.rstrip("\\/") + os.sep)


def _make_writable_and_retry(function, path, _error) -> None:
    os.chmod(path, stat.S_IWRITE)
    function(path)


class Uninstaller:
    def __init__(
        self,
        apps_root: Path,
        state: StateStore,
        probes: Probes | None = None,
        running: Callable[[Path], list[Path]] = windows.processes_in,
        run_process: Callable[..., subprocess.CompletedProcess] = subprocess.run,
        sleep: Callable[[float], None] = time.sleep,
        wait: float = UNINSTALL_WAIT,
        logs: Path | None = None,
        remove_entry: Callable[[str], bool] = windows.remove_user_uninstall_entry,
        bin_root: Path | None = None,
    ) -> None:
        self.bin_root = bin_root
        self.logs = logs
        self.remove_entry = remove_entry
        self.apps_root = apps_root
        self.state = state
        self.probes = probes or Probes()
        self.running = running
        self.run_process = run_process
        self.sleep = sleep
        self.wait = wait

    # --- what can be uninstalled ----------------------------------------------------------------------

    @staticmethod
    def support(installation: Installation | None) -> str | None:
        """``None`` when ReefKit can uninstall this copy, otherwise the reason shown to the user."""
        if installation is None:
            return "Cette application n'est pas installée."
        if installation.kind in ("portable", "installer"):
            return None
        return (
            "Cette copie n'a pas été installée par ReefKit : désinstallez-la depuis Paramètres Windows › "
            "Applications, ou supprimez son dossier vous-même."
        )

    def _ensure_closed(self, folder: Path) -> None:
        try:
            busy = self.running(folder)
        except windows.ProcessListUnavailable as error:
            raise InstallError(
                "Impossible de vérifier si l'application est ouverte : désinstallation reportée."
            ) from error
        if busy:
            raise AppRunning(busy)

    # --- entry point ------------------------------------------------------------------------------------

    def uninstall(self, app: AppEntry, installation: Installation | None) -> UninstallResult:
        problem = self.support(installation)
        if problem or installation is None:
            raise UninstallUnsupported(problem or "Cette application n'est pas installée.")
        remove = self._portable if installation.kind == "portable" else self._inno
        result = remove(app, installation)
        if self.bin_root is not None:
            stable_path.remove(self.bin_root, app.id)
        self.state.set_record(app.id, None)
        for mark in ("notified", "postponed", "seen_notes"):
            self.state.mark(mark, app.id, None)
        log.info("uninstall.done app=%s kind=%s leftovers=%s", app.id, result.kind, result.leftovers)
        return result

    # --- portable copies -------------------------------------------------------------------------------

    def _portable(self, app: AppEntry, installation: Installation) -> UninstallResult:
        root = self.apps_root / app.id
        if not _plain_directory(self.apps_root) or not _plain_directory(root):
            raise InstallError("Dossier de l'application introuvable ou non sûr : rien n'a été supprimé.")
        if root.resolve().parent != self.apps_root.resolve() or root.name != app.id:
            raise InstallError("Dossier de l'application hors de l'emplacement de ReefKit : rien n'a été supprimé.")
        if not _inside(installation.directory, root):
            raise InstallError("La copie enregistrée n'est pas dans le dossier de ReefKit : rien n'a été supprimé.")
        for entry in root.rglob("*"):
            if entry.is_symlink() or getattr(entry, "is_junction", lambda: False)():
                raise InstallError("Le dossier contient un lien vers un autre emplacement : rien n'a été supprimé.")
        self._ensure_closed(root)
        trash = self.apps_root / f"{TRASH_PREFIX}{app.id}-{datetime.now():%Y%m%d%H%M%S}"
        try:
            root.replace(trash)  # atomic: a locked file makes it fail before anything is deleted
        except PermissionError as error:
            raise InstallError(
                "Des fichiers de l'application sont utilisés par un autre programme : fermez-le puis réessayez. "
                "Rien n'a été supprimé."
            ) from error
        leftovers = False
        try:
            shutil.rmtree(trash, onexc=_make_writable_and_retry)
        except OSError as error:
            leftovers = True
            log.warning("uninstall.leftovers app=%s error=%s", app.id, type(error).__name__)
        return UninstallResult(app.id, "portable", leftovers)

    def purge_trash(self) -> int:
        """Remove folders left by an earlier uninstall (locked files at the time). Returns how many went away."""
        removed = 0
        if not _plain_directory(self.apps_root):
            return 0
        for folder in self.apps_root.iterdir():
            if folder.name.startswith(TRASH_PREFIX) and _plain_directory(folder):
                shutil.rmtree(folder, ignore_errors=True)
                removed += not folder.exists()
        return removed

    # --- Inno Setup installations ---------------------------------------------------------------------

    def official_uninstaller(self, app: AppEntry, installation: Installation) -> Path:
        """The ``unins###.exe`` of this installation, as declared by its uninstall key. Never a guessed path."""
        if app.installer is None:
            raise UninstallUnsupported("Le catalogue ne décrit pas l'installeur de cette application.")
        for values in self.probes.uninstall_entries(app.installer.app_id, app.installer.uninstall_key):
            command = str(values.get("UninstallString") or "")
            try:
                parts = shlex.split(command, posix=False)
            except ValueError:
                continue
            if not parts:
                continue
            candidate = Path(parts[0].strip('"'))
            if (
                INNO_UNINSTALLER.match(candidate.name)
                and candidate.is_file()
                and _inside(candidate, installation.directory)
            ):
                return candidate
        raise UninstallUnsupported(
            "Désinstalleur officiel introuvable : désinstallez l'application depuis Paramètres Windows › Applications."
        )

    def _inno(self, app: AppEntry, installation: Installation) -> UninstallResult:
        uninstaller = self.official_uninstaller(app, installation)
        self._ensure_closed(installation.directory)
        command = [str(uninstaller), *INNO_SILENT]
        if self.logs is not None:
            self.logs.mkdir(parents=True, exist_ok=True)
            command.append(f"/LOG={self.logs / f'{app.id}-uninstall-{datetime.now():%Y%m%d-%H%M%S}.log'}")
        log.info("uninstall.inno app=%s", app.id)
        try:
            result = self.run_process(command, timeout=self.wait, check=False)
        except OSError as error:
            if getattr(error, "winerror", None) == 740:
                raise InstallError(
                    "Le désinstalleur demande des droits d'administrateur : rien n'a été fait."
                ) from error
            raise InstallError("Impossible de lancer le désinstalleur de l'application.") from error
        except subprocess.TimeoutExpired as error:
            raise InstallError("Le désinstalleur ne répond plus.") from error
        if result.returncode != 0:
            raise InstallError(f"Le désinstalleur a échoué (code {result.returncode}).")
        waited = 0.0
        while installation.executable.exists() and waited < self.wait:
            self.sleep(1.0)
            waited += 1.0
        if installation.executable.exists():
            raise InstallError("La désinstallation n'est pas terminée : réessayez dans un instant.")
        # The uninstaller removes its Windows entry last (it runs again from %TEMP%): wait for that too.
        while self._entries(app) and waited < self.wait:
            self.sleep(1.0)
            waited += 1.0
        orphan = self._entries(app)
        if orphan:
            # The application is gone but Windows would still list it: remove this AppId's own user entry,
            # only when none of its entries points to an existing executable.
            alive = any(
                (Path(str(values.get("InstallLocation") or "").strip('"')) / app.executable_name).is_file()
                for values in orphan
            )
            removed = not alive and self.remove_entry(app.installer.app_id)
            log.warning("uninstall.orphan_entry app=%s removed=%s", app.id, removed)
        return UninstallResult(app.id, "installer")

    def _entries(self, app: AppEntry) -> list[dict[str, object]]:
        return list(self.probes.uninstall_entries(app.installer.app_id, app.installer.uninstall_key))
