"""Find where an application is really installed, whatever installed it."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from reefkit_launcher.core import versions, windows
from reefkit_launcher.core.catalog import AppEntry
from reefkit_launcher.core.storage import STABLE, InstallRecord

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Installation:
    kind: str  # portable | installer | manual | detected
    executable: Path
    version: str | None
    directory: Path
    source: str  # human-readable origin, for the details page and logs
    channel: str = STABLE  # stable | development (test build installed from a developer repository)

    @property
    def development(self) -> bool:
        return self.channel != STABLE

    @property
    def managed(self) -> bool:
        """ReefKit can update it in place (its own portable copy, or an Inno Setup install)."""
        return self.kind in ("portable", "installer")


@dataclass
class Probes:
    """System access, injectable for tests."""

    uninstall_entries: Callable[[str, str], list[dict[str, object]]] = windows.uninstall_entries
    file_version: Callable[[Path], str | None] = windows.file_version
    expand: Callable[[str], str] = windows.expand
    # False in an isolated sandbox: installations made outside the launcher (uninstall key, known folder)
    # are ignored, so testing can never launch, update or overwrite the user's real copies.
    include_system: bool = True


def _exe_ok(path: Path, expected_name: str) -> bool:
    return path.is_file() and path.name.lower() == expected_name.lower()


def _file_version(path: Path, probes: Probes) -> str | None:
    try:
        return versions.normalize(probes.file_version(path))
    except OSError:
        return None


def detect(app: AppEntry, record: InstallRecord | None, probes: Probes | None = None) -> Installation | None:
    """Order: the launcher's own record (verified on disk), the Inno Setup uninstall entry, the default folder."""
    probes = probes or Probes()
    if not app.executable_name:
        return None  # planned or in development without publication details: nothing can be installed
    if record is not None:
        exe = Path(record.executable)
        if _exe_ok(exe, app.executable_name):
            if record.kind == "installer":
                installed = _from_uninstall(app, probes)
                if installed is not None:
                    return replace(installed, channel=record.channel)
            version = record.version
            if record.kind == "manual":
                version = _file_version(exe, probes) or record.version
            directory = Path(record.directory) if record.directory else exe.parent
            return Installation(record.kind, exe, version, directory, _source(record.kind), record.channel)
        log.info("detect.record_stale app=%s exe=%s", app.id, exe)

    installed = _from_uninstall(app, probes)
    if installed is not None:
        return installed

    if probes.include_system and app.installer and app.installer.default_directory:
        exe = Path(probes.expand(app.installer.default_directory)) / app.executable_name
        if _exe_ok(exe, app.executable_name):
            return Installation("detected", exe, _file_version(exe, probes), exe.parent, "Dossier d'installation connu")
    return None


def _from_uninstall(app: AppEntry, probes: Probes) -> Installation | None:
    if app.installer is None or not probes.include_system:
        return None
    for values in probes.uninstall_entries(app.installer.app_id, app.installer.uninstall_key):
        location = str(values.get("InstallLocation") or values.get("Inno Setup: App Path") or "").strip('"')
        if not location:
            continue
        exe = Path(location) / app.executable_name
        if _exe_ok(exe, app.executable_name):
            version = versions.normalize(str(values.get("DisplayVersion") or "")) or _file_version(exe, probes)
            return Installation("installer", exe, version, exe.parent, "Installeur Windows")
    return None


def _source(kind: str) -> str:
    return {
        "portable": "Installée par ReefKit",
        "installer": "Installeur Windows",
        "manual": "Exécutable choisi manuellement",
    }.get(kind, "Détectée")


def validate_manual_choice(app: AppEntry, path: Path) -> str | None:
    """Error message (French) when a user-picked executable cannot belong to ``app``; ``None`` when fine."""
    if not path.is_file():
        return "Le fichier choisi n'existe pas."
    if path.name.lower() != app.executable_name.lower():
        return f"L'exécutable de {app.display_name} doit s'appeler {app.executable_name}."
    return None
