"""What ReefKit keeps to work faster or offline, how much room it takes, and a safe way to give it back.

Everything here is a *copy* of something that can be fetched or computed again: partial downloads, release
information, the pictures, animations and sounds a signed manifest points to. Clearing it never touches the
installed applications, their data, ``settings.json`` / ``state.json`` (preferences, favourites, unlocks), the
backups made before an import, the previous versions kept for « Restaurer », the last valid catalogue and the
signed manifests that came with it. A link (symbolic or junction) is never followed, only measured as nothing and
left alone; a file that is in use or cannot be removed is skipped and counted, never forced. Qt-free.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass
from pathlib import Path

from reefkit_launcher.core.downloader import OWNER_MARKER
from reefkit_launcher.paths import AppPaths

log = logging.getLogger(__name__)

STALE_SECONDS = 3600  # an atomic write that left its temporary file behind this long ago was interrupted


@dataclass(frozen=True)
class Category:
    id: str
    label: str
    cost: str  # what clearing it implies, in one sentence (shown before the user confirms)


DOWNLOADS = Category(
    "downloads",
    "Téléchargements temporaires",
    "les archives et téléchargements incomplets seront téléchargés de nouveau lors d'une prochaine installation",
)
RELEASES = Category(
    "releases",
    "Informations de versions",
    "les dernières versions ne seront plus connues hors ligne avant la prochaine vérification des mises à jour",
)
IMAGES = Category(
    "images",
    "Images et mascottes distantes",
    "elles seront redemandées à la prochaine actualisation du catalogue (les images livrées servent d'ici là)",
)
MEDIA = Category(
    "media",
    "Animations et sons distants",
    "ils seront redemandés à la prochaine actualisation du catalogue (les animations livrées servent d'ici là)",
)
LEFTOVERS = Category(
    "leftovers",
    "Fichiers temporaires périmés",
    "ce sont des restes d'écritures interrompues : rien n'est à retélécharger",
)
CATEGORIES = (DOWNLOADS, RELEASES, IMAGES, MEDIA, LEFTOVERS)


@dataclass(frozen=True)
class Usage:
    category: Category
    size: int = 0
    files: int = 0


@dataclass(frozen=True)
class Cleared:
    freed: int = 0
    removed: int = 0
    skipped: int = 0  # files left in place: in use, locked, or not ours to remove

    def __add__(self, other: Cleared) -> Cleared:
        return Cleared(self.freed + other.freed, self.removed + other.removed, self.skipped + other.skipped)


def _is_link(entry: os.DirEntry) -> bool:
    return entry.is_symlink() or entry.is_junction()


def _files(folder: Path) -> Iterator[os.DirEntry]:
    """Every regular file under ``folder``, never entering a link."""
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if _is_link(entry):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    yield from _files(Path(entry.path))
                elif entry.is_file(follow_symlinks=False):
                    yield entry
    except OSError:
        return


class _Roots:
    """Where each category lives: a list of ``(folder, accept(name) -> bool)``."""

    def __init__(self, paths: AppPaths) -> None:
        catalog = paths.cache / "catalog"
        self.paths = paths
        self.roots: dict[str, list[tuple[Path, Callable[[os.DirEntry], bool]]]] = {
            DOWNLOADS.id: [(paths.downloads, lambda entry: entry.name != OWNER_MARKER)],
            RELEASES.id: [(paths.cache / "releases", _always), (paths.cache / "history", _always)],
            IMAGES.id: [(catalog / "icons", _always)],
            MEDIA.id: [(catalog / "animations", _always), (paths.cache / "sounds", _always)],
            LEFTOVERS.id: [(paths.cache, _stale_temporary)],
        }

    def usable(self, category_id: str) -> list[tuple[Path, Callable[[os.DirEntry], bool]]]:
        """The roots of a category that may be touched. Downloads belong to ReefKit only where it marked the folder
        (a REEFKIT_HOME pointed at someone's own folder is left alone)."""
        if category_id == DOWNLOADS.id and not (self.paths.downloads / OWNER_MARKER).is_file():
            return []
        return [root for root in self.roots[category_id] if not _linked(root[0], self.paths.home)]


def _linked(folder: Path, home: Path) -> bool:
    """A link at ``folder`` or between it and ReefKit's own folder: what it leads to is not ours to empty (a junction
    from ``Downloads`` to the user's real Downloads folder, say). ``home`` itself may be one: moving ReefKit is fine."""
    while folder != home and folder.parent != folder:
        if folder.is_symlink() or folder.is_junction():
            return True
        folder = folder.parent
    return False


def _always(entry: os.DirEntry) -> bool:
    return True


def _stale_temporary(entry: os.DirEntry) -> bool:
    """A leftover of ``write_text_atomic`` (``.<name>.<pid>.<thread>.tmp``) that nothing has touched for an hour."""
    if not (entry.name.startswith(".") and entry.name.endswith(".tmp")):
        return False
    try:
        return time.time() - entry.stat(follow_symlinks=False).st_mtime > STALE_SECONDS
    except OSError:
        return False


def measure(paths: AppPaths) -> list[Usage]:
    """The room each category takes (a worker should call this: it walks the folders)."""
    roots = _Roots(paths)
    usages = []
    for category in CATEGORIES:
        size = files = 0
        for folder, accept in roots.usable(category.id):
            for entry in _files(folder):
                if accept(entry):
                    files += 1
                    try:
                        size += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        usages.append(Usage(category, size, files))
    return usages


def clear(
    paths: AppPaths, only: Collection[str] | None = None, cancelled: Callable[[], bool] = lambda: False
) -> Cleared:
    """Remove the files of the categories in ``only`` (default: all); see the module docstring for what stays."""
    roots = _Roots(paths)
    result = Cleared()
    for category in CATEGORIES:
        if only is not None and category.id not in only:
            continue
        for folder, accept in roots.usable(category.id):
            for entry in list(_files(folder)):
                if cancelled():
                    return result
                if not accept(entry):
                    continue
                try:
                    size = entry.stat(follow_symlinks=False).st_size
                    Path(entry.path).unlink()
                except OSError as error:  # in use (a movie being played, a download) or locked: left as it is
                    log.info("cache.skipped path=%s error=%s", entry.path, error)
                    result += Cleared(skipped=1)
                else:
                    result += Cleared(size, 1)
            if category is not LEFTOVERS:  # that one only picks files out of the whole cache folder
                _remove_empty_folders(folder)
    return result


def _remove_empty_folders(folder: Path) -> None:
    """Empty sub-folders left behind (never ``folder`` itself, never a link, never a folder that still holds files)."""
    try:
        with os.scandir(folder) as entries:
            children = [Path(e.path) for e in entries if e.is_dir(follow_symlinks=False) and not _is_link(e)]
    except OSError:
        return
    for child in children:
        _remove_empty_folders(child)
        try:
            child.rmdir()  # refuses a folder that is not empty
        except OSError:
            continue
