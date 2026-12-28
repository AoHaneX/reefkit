"""Filesystem locations, valid both from sources and from a PyInstaller build."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent


def resource_dir() -> Path:
    """Folder holding the bundled ``assets`` folder and ``catalog.json``."""
    frozen_root = getattr(sys, "_MEIPASS", None)
    if frozen_root:
        return Path(frozen_root) / "reefkit_launcher"
    return PACKAGE_DIR


def asset(*parts: str) -> Path:
    return resource_dir().joinpath("assets", *parts)


def bundled_catalog() -> Path:
    """The catalogue shipped with the launcher.

    In a build it is copied next to the assets; from sources it is the authoring copy at the
    repository root (``reefkit/catalog.json``), so there is a single source of truth.
    """
    bundled = resource_dir() / "catalog.json"
    if bundled.is_file():
        return bundled
    return PACKAGE_DIR.parents[1] / "catalog.json"


def bundled_secrets() -> Path:
    """The secrets registry shipped with the launcher (``assets/secrets.json``, in sources and in a build)."""
    return asset("secrets.json")


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def is_sandbox() -> bool:
    """True when REEFKIT_HOME points the launcher at a test folder instead of the real profile."""
    return bool(os.environ.get("REEFKIT_HOME"))


def sandbox_isolated() -> bool:
    """A sandbox ignores the PC's real installations unless REEFKIT_SANDBOX_SYSTEM=1 asks to include them."""
    return is_sandbox() and os.environ.get("REEFKIT_SANDBOX_SYSTEM") != "1"


def default_home() -> Path:
    override = os.environ.get("REEFKIT_HOME")
    if override:
        return Path(override)
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "ReefKit"


@dataclass(frozen=True)
class AppPaths:
    """Every folder the launcher writes to. All live under one root, outside the managed apps' data."""

    home: Path

    @classmethod
    def default(cls) -> AppPaths:
        return cls(default_home())

    @property
    def apps(self) -> Path:
        return self.home / "Apps"

    @property
    def bin(self) -> Path:
        """Stable launch points of the tools (junctions to the current version), see core/stable_path.py."""
        return self.home / "bin"

    @property
    def cache(self) -> Path:
        return self.home / "Cache"

    @property
    def downloads(self) -> Path:
        return self.home / "Downloads"

    @property
    def logs(self) -> Path:
        return self.home / "Logs"

    @property
    def settings_file(self) -> Path:
        return self.home / "settings.json"

    @property
    def state_file(self) -> Path:
        return self.home / "state.json"

    @property
    def usage_file(self) -> Path:
        """The local usage counters (numbers only, never sent anywhere), see core/usage.py."""
        return self.home / "usage.json"

    @property
    def developer_file(self) -> Path:
        """Optional developer configuration (private test-build repositories). Never bundled, never a token."""
        return self.home / "developer.json"

    def app_dir(self, app_id: str) -> Path:
        return self.apps / app_id

    def versions_dir(self, app_id: str) -> Path:
        return self.app_dir(app_id) / "versions"

    def ensure(self) -> None:
        from reefkit_launcher.core.downloader import claim_folder

        for folder in (self.home, self.apps, self.cache, self.logs):
            folder.mkdir(parents=True, exist_ok=True)
        # The real profile (%LOCALAPPDATA%\ReefKit) is ReefKit's own; a REEFKIT_HOME folder is only trusted if
        # its Downloads folder is new or empty.
        claim_folder(self.downloads, trusted=not is_sandbox())
