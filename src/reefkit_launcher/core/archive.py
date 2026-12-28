"""Safe ZIP extraction: no path traversal, no links, bounded size."""

from __future__ import annotations

import hashlib
import shutil
import stat
import zipfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath

MAX_FILES = 50_000
MAX_TOTAL_SIZE = 8 * 1024**3  # 8 GiB uncompressed
MAX_RATIO = 200  # per-file compression ratio above which an entry is treated as a zip bomb
_FORBIDDEN_CHARS = set('<>"|?*')
_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    f"{prefix}{digit}" for prefix in ("COM", "LPT") for digit in "0123456789¹²³"
}


class UnsafeArchive(Exception):
    """The archive tries to write outside its folder, contains links, or is suspiciously large."""


def _member_path(name: str) -> PurePosixPath:
    normalized = name.replace("\\", "/")
    path = PurePosixPath(normalized)
    if normalized.startswith("/") or (path.parts and ":" in path.parts[0]):
        raise UnsafeArchive(f"chemin absolu interdit : {name}")
    if any(part == ".." for part in path.parts):
        raise UnsafeArchive(f"remontée de dossier interdite : {name}")
    parts = normalized.rstrip("/").split("/")
    if any(part in ("", ".") for part in parts):
        raise UnsafeArchive(f"chemin invalide : {name}")
    for part in parts:
        # Windows drops a trailing dot or space ("App.exe." is App.exe), reads ":" as an alternate data
        # stream and maps reserved device names to devices: all three would bypass the checks below.
        if ":" in part or part[-1] in ". " or any(char in _FORBIDDEN_CHARS or ord(char) < 32 for char in part):
            raise UnsafeArchive(f"nom de fichier interdit sous Windows : {name}")
        if part.split(".")[0].rstrip(" ").upper() in _RESERVED_NAMES:
            raise UnsafeArchive(f"nom réservé par Windows : {name}")
    return path


def inspect(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    """Validate every entry before anything is written; returns the entries to extract."""
    entries = archive.infolist()
    if len(entries) > MAX_FILES:
        raise UnsafeArchive(f"trop de fichiers ({len(entries)})")
    total = 0
    seen: set[str] = set()
    for info in entries:
        path = _member_path(info.filename)
        mode = info.external_attr >> 16
        if stat.S_ISLNK(mode):
            raise UnsafeArchive(f"lien symbolique interdit : {info.filename}")
        key = str(path).lower()
        if key in seen:
            raise UnsafeArchive(f"entrée en double : {info.filename}")
        seen.add(key)
        total += info.file_size
        if info.compress_size and info.file_size / info.compress_size > MAX_RATIO and info.file_size > 50 * 1024**2:
            raise UnsafeArchive(f"taux de compression suspect : {info.filename}")
    if total > MAX_TOTAL_SIZE:
        raise UnsafeArchive("archive trop volumineuse une fois extraite")
    return entries


def extract(
    zip_path: Path,
    destination: Path,
    cancelled: Callable[[], bool] = lambda: False,
    progress: Callable[[int, int], None] | None = None,
) -> None:
    """Extract into ``destination`` (created, must not exist yet). Partial output is removed on failure."""
    destination.mkdir(parents=True, exist_ok=False)
    root = destination.resolve()
    try:
        with zipfile.ZipFile(zip_path) as archive:
            entries = inspect(archive)
            total = sum(info.file_size for info in entries) or 1
            done = 0
            for info in entries:
                if cancelled():
                    raise InterruptedError("extraction annulée")
                target = (root / _member_path(info.filename)).resolve()
                if not target.is_relative_to(root):
                    raise UnsafeArchive(f"sortie du dossier cible : {info.filename}")
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                written = 0
                with archive.open(info) as source, open(target, "wb") as sink:
                    while chunk := source.read(1024 * 1024):
                        written += len(chunk)
                        if written > info.file_size:
                            raise UnsafeArchive(f"taille annoncée dépassée : {info.filename}")
                        sink.write(chunk)
                done += info.file_size
                if progress:
                    progress(done, total)
    except BaseException:
        shutil.rmtree(destination, ignore_errors=True)
        raise


def _digest(stream) -> str:
    digest = hashlib.sha256()
    while chunk := stream.read(1024 * 1024):
        digest.update(chunk)
    return digest.hexdigest()


def differences(
    zip_path: Path,
    folder: Path,
    cancelled: Callable[[], bool] = lambda: False,
    progress: Callable[[int, int], None] | None = None,
) -> tuple[int, list[str]]:
    """Compare every file of a (verified) archive with the same file under ``folder``; nothing is written.

    Returns how many files were compared and the names of those that are missing or different (size, then
    SHA-256). A link or junction under ``folder`` is never followed: whatever it leads to outside the folder
    counts as different, and is never read. Extra files in ``folder`` are not reported.
    """
    root = folder.resolve()
    compared, different = 0, []
    with zipfile.ZipFile(zip_path) as archive:
        entries = inspect(archive)
        total = sum(info.file_size for info in entries) or 1
        done = 0
        for info in entries:
            if cancelled():
                raise InterruptedError("comparaison annulée")
            if info.is_dir():
                continue
            compared += 1
            if not _same_file(archive, info, root, root / _member_path(info.filename)):
                different.append(info.filename)
            done += info.file_size
            if progress:
                progress(done, total)
    return compared, different


def _same_file(archive: zipfile.ZipFile, info: zipfile.ZipInfo, root: Path, target: Path) -> bool:
    try:
        real = target.resolve(strict=True)
        if not real.is_relative_to(root) or not real.is_file() or real.stat().st_size != info.file_size:
            return False
        with archive.open(info) as expected, open(real, "rb") as found:
            return _digest(expected) == _digest(found)
    except OSError:
        return False
