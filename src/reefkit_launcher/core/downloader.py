"""Resumable, cancellable, verified downloads of release assets."""

from __future__ import annotations

import hashlib
import http.client
import logging
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from reefkit_launcher.core.http import NetworkError, Transport, check_url

log = logging.getLogger(__name__)

CHUNK = 256 * 1024
RETRIES = 3
# Proof that a downloads folder belongs to ReefKit: cleaning empties only a folder that carries it.
OWNER_MARKER = ".reefkit-downloads"


def claim_folder(folder: Path, trusted: bool) -> None:
    """Create ``folder`` and mark it as ReefKit's, if it is new, empty, or ``trusted`` (the real profile).

    A folder that already holds other files is never claimed when it is not trusted: with ``REEFKIT_HOME``
    pointing at, say, the user's profile, its ``Downloads`` folder is the user's own and must never be
    emptied by « Nettoyer le cache ».
    """
    folder.mkdir(parents=True, exist_ok=True)
    marker = folder / OWNER_MARKER
    if marker.is_file():
        return
    if trusted or not any(folder.iterdir()):
        marker.write_text("Dossier de téléchargements de ReefKit : son contenu peut être supprimé.\n", "utf-8")


class DownloadError(Exception):
    user_message = "Le téléchargement a échoué."


class DownloadCancelled(DownloadError):
    user_message = "Téléchargement annulé."


class IntegrityError(DownloadError):
    user_message = "Le fichier téléchargé est corrompu ou ne correspond pas à la release."


class NotEnoughSpace(DownloadError):
    user_message = "Espace disque insuffisant."


@dataclass(frozen=True)
class DownloadRequest:
    url: str
    file_name: str
    size: int
    sha256: str | None


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def ensure_free_space(folder: Path, needed: int) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(folder).free
    if free < needed:
        raise NotEnoughSpace(f"{needed} octets nécessaires, {free} disponibles dans {folder}")


class Downloader:
    def __init__(self, transport: Transport, folder: Path, sleep: Callable[[float], None] = time.sleep) -> None:
        self.transport = transport
        self.folder = folder
        self.sleep = sleep

    def download(
        self,
        request: DownloadRequest,
        progress: Callable[[int, int], None] | None = None,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> Path:
        """Download to ``folder/file_name``, resuming after interruptions; verify size and SHA-256.

        The data is written to a ``.part`` file that is only renamed once verified; it is removed on
        cancellation or verification failure, and kept for resume after a network error.
        """
        check_url(request.url)
        if "/" in request.file_name or "\\" in request.file_name or request.file_name in ("", ".", ".."):
            raise DownloadError(f"nom de fichier invalide : {request.file_name!r}")
        ensure_free_space(self.folder, request.size + 64 * 1024**2)
        final = self.folder / request.file_name
        part = final.with_name(final.name + ".part")
        attempt = 0
        while True:
            try:
                self._fetch(request, part, progress, cancelled)
                break
            except DownloadCancelled:
                part.unlink(missing_ok=True)
                raise
            except NetworkError as error:
                attempt += 1
                log.warning("download.retry file=%s attempt=%d error=%s", request.file_name, attempt, error)
                if attempt >= RETRIES:
                    raise DownloadError(f"connexion interrompue : {error}") from error
                self.sleep(min(2**attempt, 10))
        size = part.stat().st_size
        if request.size and size != request.size:
            part.unlink(missing_ok=True)
            raise IntegrityError(f"taille {size} ≠ {request.size} attendus")
        if request.sha256:
            actual = sha256_of(part)
            if actual != request.sha256.lower():
                part.unlink(missing_ok=True)
                raise IntegrityError(f"SHA-256 {actual} ≠ {request.sha256}")
        part.replace(final)
        log.info("download.done file=%s size=%d verified=%s", request.file_name, size, bool(request.sha256))
        return final

    def _fetch(
        self,
        request: DownloadRequest,
        part: Path,
        progress: Callable[[int, int], None] | None,
        cancelled: Callable[[], bool],
    ) -> None:
        offset = part.stat().st_size if part.exists() else 0
        if request.size and offset >= request.size:
            if offset > request.size:
                part.unlink()
                offset = 0
            else:
                return
        headers = {"Accept": "application/octet-stream"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        response = self.transport.get(request.url, headers, timeout=30)
        try:
            if response.status == 200 and offset:
                offset = 0  # server ignored the range: start over
            elif response.status == 416:
                part.unlink(missing_ok=True)
                raise NetworkError("plage refusée, nouvel essai depuis le début")
            elif response.status not in (200, 206):
                raise DownloadError(f"HTTP {response.status}")
            total = request.size or int(response.header("Content-Length") or 0) + offset
            done = offset
            with open(part, "ab" if offset else "wb") as sink:
                for chunk in response.iter_chunks(CHUNK):
                    if cancelled():
                        raise DownloadCancelled("annulé")
                    sink.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, total)
            if request.size and done < request.size:
                raise NetworkError(f"flux interrompu à {done}/{request.size} octets")
        except (OSError, http.client.HTTPException) as error:  # socket timeout, reset, IncompleteRead
            raise NetworkError(str(error) or type(error).__name__) from error
        finally:
            response.close()

    def clean(self) -> int:
        """Remove leftovers (partial or finished downloads); returns the bytes freed.

        Only in a folder ReefKit owns (see ``claim_folder``); links are never followed.
        """
        freed = 0
        if not self.folder.is_dir():
            return 0
        if not (self.folder / OWNER_MARKER).is_file():
            log.warning("download.clean_refused folder=%s reason=not_owned", self.folder)
            return 0
        for item in self.folder.iterdir():
            if item.name == OWNER_MARKER:
                continue
            try:
                if item.is_symlink() or item.is_junction():
                    item.unlink()  # the link only, never what it points to
                elif item.is_file():
                    freed += item.stat().st_size
                    item.unlink()
                elif item.is_dir():
                    freed += sum(f.stat().st_size for f in item.rglob("*") if f.is_file())
                    shutil.rmtree(item)
            except OSError as error:
                log.warning("download.clean_failed path=%s error=%s", item, error)
        return freed
