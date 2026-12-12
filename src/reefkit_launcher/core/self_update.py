"""Find and prepare a stable release of ReefKit itself."""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from reefkit_launcher import LAUNCHER_REPOSITORY, __version__
from reefkit_launcher.core import archive, versions, windows
from reefkit_launcher.core.github import AssetInfo, FetchResult
from reefkit_launcher.core.installer import InstallError, InstallManager, Progress
from reefkit_launcher.core.resolver import ResolvedRelease

APP_ID = "{7FC9E222-77EC-40C3-B5AC-4D40F7765988}"
UNINSTALL_KEY = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_ID}_is1"


@dataclass(frozen=True)
class LauncherUpdate:
    release: ResolvedRelease
    asset: AssetInfo
    executable: Path
    installer_scope: str | None

    @property
    def version(self) -> str:
        return self.release.version

    @property
    def portable_target(self) -> Path:
        folder = self.executable.parent
        # Keep successive versions next to each other, including when the original ZIP was extracted loose.
        return folder.parent / f"ReefKit-v{self.version}"


def find_update(fetched: FetchResult, executable: Path) -> LauncherUpdate | None:
    release = fetched.release
    if fetched.error or not release or release.prerelease or not versions.is_newer(release.version, __version__):
        return None

    def asset(name: str) -> AssetInfo | None:
        found = release.asset(name)
        expected = f"https://github.com/{LAUNCHER_REPOSITORY}/releases/download/{release.tag}/{name}"
        return found if found and found.download_url == expected and found.size > 0 else None

    if versions.version_from_tag(release.tag) != release.version:
        return None
    base = f"ReefKit-v{release.version}"
    setup = asset(f"{base}-setup.exe")
    portable = asset(f"{base}-win64.zip")
    checksums = asset("SHA256SUMS.txt")
    scope = installer_scope(executable)
    selected = setup if scope else portable
    if selected is None or (checksums is None and selected.sha256 is None):
        return None
    resolved = ResolvedRelease(release, portable, setup, checksums, "ReefKit.exe", "checksums-file", legacy=False)
    return LauncherUpdate(resolved, selected, executable, scope)


def installer_scope(executable: Path) -> str | None:
    executable = executable.resolve()
    for hive, scope in (("HKCU", "/CURRENTUSER"), ("HKLM", "/ALLUSERS")):
        entry = windows.read_registry_values(f"{hive}\\{UNINSTALL_KEY}") or {}
        location = entry.get("InstallLocation")
        if isinstance(location, str) and location and (Path(location) / "ReefKit.exe").resolve() == executable:
            return scope
    return None


def prepare_update(
    update: LauncherUpdate,
    installer: InstallManager,
    report: Callable[[Progress], None],
    cancelled: Callable[[], bool],
) -> tuple[Path, tuple[str, ...]]:
    if not update.installer_scope and update.portable_target.exists():
        raise InstallError(f"Le dossier existe déjà : {update.portable_target}. Renommez-le pour réessayer.")
    package = installer.download_release_asset(update.release, update.asset, report, cancelled)
    if update.installer_scope:
        return package, (update.installer_scope, "/NORESTART", f"/DIR={update.executable.parent}")

    target = update.portable_target
    try:
        report(Progress("extract"))
        with tempfile.TemporaryDirectory(prefix=".reefkit-update-", dir=target.parent) as staging:
            extracted = Path(staging) / "release"
            archive.extract(package, extracted, cancelled, lambda done, total: report(Progress("extract", done, total)))
            if not (extracted / "ReefKit.exe").is_file() or not (extracted / "_internal").is_dir():
                raise InstallError("L’archive ne contient pas une copie complète de ReefKit.")
            if cancelled():
                raise InterruptedError("Mise à jour annulée.")
            # Windows rename refuses to replace an existing destination folder.
            extracted.rename(target)
    finally:
        package.unlink(missing_ok=True)
    return target / "ReefKit.exe", ()
