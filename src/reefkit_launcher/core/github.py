"""GitHub Releases client: public REST API, no token, ETag cache, rate-limit aware."""

from __future__ import annotations

import contextlib
import json
import logging
import time
import zlib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from reefkit_launcher.core import storage, versions
from reefkit_launcher.core.http import NetworkError, Transport

log = logging.getLogger(__name__)

API = "https://api.github.com"
API_HEADERS = {
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    "Accept-Encoding": "gzip",  # release lists are text with long notes; the transport does not decompress
}
# A release list of 100 entries with long notes stays far below this; anything larger is refused unread.
MAX_API_RESPONSE = 16 * 1024 * 1024
HISTORY_SCHEMA = 2  # 2: every history entry carries the files of its release


class GitHubError(Exception):
    """Base class; ``user_message`` is shown in the interface (French)."""

    user_message = "Erreur GitHub."


class ReleaseNotFound(GitHubError):
    user_message = "Aucune version publiée pour le moment."


class RateLimited(GitHubError):
    user_message = "Limite de requêtes GitHub atteinte. Nouvel essai plus tard."

    def __init__(self, reset_at: float) -> None:
        super().__init__(f"rate limited until {reset_at:.0f}")
        self.reset_at = reset_at


class ServerError(GitHubError):
    user_message = "GitHub est momentanément indisponible."


class Offline(GitHubError):
    user_message = "Pas de connexion à GitHub."


class InvalidResponse(GitHubError):
    user_message = "Réponse de GitHub inattendue."


@dataclass(frozen=True)
class AssetInfo:
    name: str
    size: int
    download_url: str
    sha256: str | None
    content_type: str = ""


@dataclass(frozen=True)
class ReleaseInfo:
    tag: str
    version: str
    name: str
    body: str
    published_at: str
    html_url: str
    prerelease: bool
    assets: tuple[AssetInfo, ...]

    def asset(self, name: str | None) -> AssetInfo | None:
        return next((asset for asset in self.assets if asset.name == name), None) if name else None

    @property
    def asset_names(self) -> set[str]:
        return {asset.name for asset in self.assets}


def parse_assets(raw_assets: Any, repository: str) -> list[AssetInfo]:
    """The files of a release; one that is not served from this repository's own release URLs is dropped."""
    prefix = f"https://github.com/{repository}/releases/download/".lower()
    assets = []
    for raw in raw_assets:
        if not isinstance(raw, dict) or "name" not in raw or "browser_download_url" not in raw:
            raise InvalidResponse("release: malformed asset")
        url = str(raw["browser_download_url"])
        if not url.lower().startswith(prefix):
            log.warning("github.asset_foreign_url repo=%s asset=%s", repository, raw["name"])
            continue
        digest = raw.get("digest")
        sha256 = None
        if isinstance(digest, str) and digest.startswith("sha256:") and len(digest) == 71:
            sha256 = digest[7:].lower()
        assets.append(
            AssetInfo(
                name=str(raw["name"]),
                size=int(raw.get("size") or 0),
                download_url=url,
                sha256=sha256,
                content_type=str(raw.get("content_type") or ""),
            )
        )
    return assets


def parse_release(data: Any, repository: str) -> ReleaseInfo:
    """Turn a GitHub release object into :class:`ReleaseInfo`; reject drafts and foreign download URLs."""
    if not isinstance(data, dict):
        raise InvalidResponse("release: object expected")
    try:
        tag = str(data["tag_name"])
        raw_assets = data.get("assets") or []
    except KeyError as error:
        raise InvalidResponse(f"release: missing {error}") from error
    if data.get("draft"):
        raise InvalidResponse("release: drafts are never used")
    version = versions.version_from_tag(tag)
    if version is None:
        raise InvalidResponse(f"release: tag {tag!r} is not vMAJOR.MINOR.PATCH")
    assets = parse_assets(raw_assets, repository)
    return ReleaseInfo(
        tag=tag,
        version=version,
        name=str(data.get("name") or tag),
        body=str(data.get("body") or ""),
        published_at=str(data.get("published_at") or ""),
        html_url=str(data.get("html_url") or f"https://github.com/{repository}/releases/tag/{tag}"),
        prerelease=bool(data.get("prerelease")),
        assets=tuple(assets),
    )


def release_to_dict(release: ReleaseInfo) -> dict[str, Any]:
    data = asdict(release)
    data["assets"] = [asdict(asset) for asset in release.assets]
    return data


def release_from_dict(data: dict[str, Any]) -> ReleaseInfo:
    return ReleaseInfo(**{**data, "assets": tuple(AssetInfo(**asset) for asset in data["assets"])})


@dataclass
class FetchResult:
    release: ReleaseInfo | None
    from_cache: bool
    fetched_at: float
    error: GitHubError | None = None


def _write_cache(path: Path, payload: dict[str, Any]) -> None:
    """Best effort: a cache that cannot be written (disk full, file locked) never fails the check itself."""
    try:
        storage.write_json_atomic(path, payload)
    except OSError as error:
        log.warning("github.cache_write_failed file=%s error=%s", path.name, error)


def _read_body(response) -> str:
    """The JSON text of an API answer, refused unread beyond ``MAX_API_RESPONSE``."""
    body = response.read(limit=MAX_API_RESPONSE)
    if len(body) > MAX_API_RESPONSE:
        raise InvalidResponse("answer too large")
    if (response.header("Content-Encoding") or "").lower() == "gzip":
        try:  # the limit also holds after decompression, whatever the ratio
            body = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(body, MAX_API_RESPONSE + 1)
        except zlib.error as error:
            raise InvalidResponse("invalid compressed answer") from error
        if len(body) > MAX_API_RESPONSE:
            raise InvalidResponse("answer too large")
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError as error:
        raise InvalidResponse("invalid JSON") from error


class GitHubClient:
    """Fetches the release of each repository, caching the payload and its ETag on disk.

    A ``304 Not Modified`` answer does not count against GitHub's unauthenticated rate limit
    (60 requests per hour), which keeps periodic checks cheap.
    """

    def __init__(self, transport: Transport, cache_dir: Path, clock: Any = time.time) -> None:
        self.transport = transport
        self.cache_dir = cache_dir / "releases"
        self.clock = clock
        self._blocked_until = 0.0

    def _cache_file(self, repository: str, channel: str) -> Path:
        return self.cache_dir / f"{repository.replace('/', '__')}__{channel}.json"

    def cached(self, repository: str, channel: str = "latest") -> FetchResult | None:
        path = self._cache_file(repository, channel)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            release = release_from_dict(data["release"]) if data.get("release") else None
            return FetchResult(release, True, float(data["fetched_at"]))
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _store(self, repository: str, channel: str, etag: str | None, release: ReleaseInfo | None) -> None:
        path = self._cache_file(repository, channel)
        payload = {
            "etag": etag,
            "fetched_at": self.clock(),
            "release": release_to_dict(release) if release else None,
        }
        _write_cache(path, payload)

    def _etag(self, repository: str, channel: str) -> str | None:
        try:
            return json.loads(self._cache_file(repository, channel).read_text(encoding="utf-8")).get("etag")
        except (OSError, ValueError):
            return None

    def _request(self, url: str, etag: str | None):
        if self.clock() < self._blocked_until:
            raise RateLimited(self._blocked_until)
        headers = dict(API_HEADERS)
        if etag:
            headers["If-None-Match"] = etag
        try:
            response = self.transport.get(url, headers)
        except NetworkError as error:
            raise Offline(str(error)) from error
        status = response.status
        if status in (403, 429):
            remaining = response.header("X-RateLimit-Remaining")
            retry_after = response.header("Retry-After")
            reset = response.header("X-RateLimit-Reset")
            if not (status == 429 or remaining == "0" or retry_after):
                # A plain 403 (forbidden repository...) concerns this request only: X-RateLimit-Reset is sent
                # on every API response, so it must not pause the checks of the other repositories.
                raise GitHubError(f"HTTP 403 for {url}")
            if retry_after and retry_after.isdigit():
                self._blocked_until = self.clock() + int(retry_after)
            elif reset and reset.isdigit():
                self._blocked_until = float(reset)
            else:
                self._blocked_until = self.clock() + 60
            raise RateLimited(self._blocked_until)
        if status >= 500:
            raise ServerError(f"HTTP {status}")
        return response

    def offline_result(self, repository: str, channel: str = "latest") -> FetchResult:
        """What a check answers for a repository it did not even ask: the cache, flagged offline."""
        cached = self.cached(repository, channel)
        error = Offline("not asked: GitHub was unreachable")
        if cached is None:
            return FetchResult(None, False, self.clock(), error)
        return FetchResult(cached.release, True, cached.fetched_at, error)

    def fetch_latest(self, repository: str, channel: str = "latest") -> FetchResult:
        """The newest stable release (``latest``) or, for a future beta channel, the newest including prereleases."""
        etag = self._etag(repository, channel)
        if channel == "latest":
            url = f"{API}/repos/{repository}/releases/latest"
        else:
            url = f"{API}/repos/{repository}/releases?per_page=20"
        try:
            response = self._request(url, etag)
            if response.status == 304:
                cached = self.cached(repository, channel)
                if cached is not None:
                    self._store(repository, channel, etag, cached.release)
                    return FetchResult(cached.release, True, self.clock())
                response = self._request(url, None)
            if response.status == 404:
                self._store(repository, channel, response.header("ETag"), None)
                raise ReleaseNotFound(repository)
            if response.status != 200:
                raise InvalidResponse(f"HTTP {response.status}")
            try:
                data = json.loads(_read_body(response))
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                raise InvalidResponse("invalid JSON") from error
            release = parse_release(data, repository) if channel == "latest" else pick_release(data, repository)
            if channel == "latest" and release.prerelease:
                raise InvalidResponse("latest release is a prerelease")
            self._store(repository, channel, response.header("ETag"), release)
            log.info("github.release repo=%s tag=%s", repository, release.tag)
            return FetchResult(release, False, self.clock())
        except GitHubError as error:
            cached = self.cached(repository, channel)
            log.warning("github.fetch_failed repo=%s error=%s cached=%s", repository, error, cached is not None)
            if isinstance(error, ReleaseNotFound):
                return FetchResult(None, False, self.clock(), error)
            if cached is not None:
                return FetchResult(cached.release, True, cached.fetched_at, error)
            return FetchResult(None, False, self.clock(), error)

    # --- full history (patch notes of every release) ----------------------------------------------------

    def find_release(self, repository: str, version: str) -> ReleaseInfo | None:
        """The official release of exactly ``version``, with its files; ``None`` when it no longer exists.

        The cached history answers first; one that does not know the version (or predates the files) is fetched
        again. Pre-releases and odd tags are never returned. When that fetch fails (offline, rate limit, GitHub
        down) nothing is known about the version: the error is raised, never mistaken for « it is gone ».
        """
        wanted = versions.parse(version)
        if wanted is None:
            return None

        def lookup(entries: list[HistoryEntry]) -> ReleaseInfo | None:
            return next(
                (
                    release
                    for entry in entries
                    if versions.parse(entry.version) == wanted and (release := entry.release()) is not None
                ),
                None,
            )

        cached = self.cached_history(repository)
        found = lookup(cached.entries) if cached else None
        if found is not None:
            return found
        fetched = self.fetch_history(repository)
        found = lookup(fetched.entries)
        if found is None and fetched.error is not None and not isinstance(fetched.error, ReleaseNotFound):
            raise fetched.error
        return found

    def _history_file(self, repository: str) -> Path:
        return self.cache_dir.parent / "history" / f"{repository.replace('/', '__')}.json"

    def cached_history(self, repository: str) -> HistoryResult | None:
        """The last history fetched, readable offline."""
        try:
            data = json.loads(self._history_file(repository).read_text(encoding="utf-8"))
            entries = sort_history([_history_from_dict(entry) for entry in data["entries"]])
            return HistoryResult(entries, True, float(data["fetched_at"]))
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _store_history(self, repository: str, etag: str | None, entries: list[HistoryEntry]) -> None:
        path = self._history_file(repository)
        payload = {
            "etag": etag,
            "schema": HISTORY_SCHEMA,
            "fetched_at": self.clock(),
            "entries": _history_to_dict(entries),
        }
        _write_cache(path, payload)

    def fetch_history(self, repository: str) -> HistoryResult:
        """Every published release (up to 100, newest first), cached with its ETag; the cache on any failure."""
        cached = self.cached_history(repository)
        etag = None
        with contextlib.suppress(OSError, ValueError):
            saved = json.loads(self._history_file(repository).read_text(encoding="utf-8"))
            # A history cached before the files were kept must be fetched again, whatever GitHub says about its ETag.
            etag = saved.get("etag") if saved.get("schema") == HISTORY_SCHEMA else None
        url = f"{API}/repos/{repository}/releases?per_page=100"
        try:
            response = self._request(url, etag if cached else None)
            if response.status == 304 and cached is not None:
                self._store_history(repository, etag, cached.entries)
                return HistoryResult(cached.entries, True, self.clock())
            if response.status == 404:
                self._store_history(repository, None, [])
                return HistoryResult([], False, self.clock(), ReleaseNotFound(repository))
            if response.status != 200:
                raise InvalidResponse(f"HTTP {response.status}")
            try:
                data = json.loads(_read_body(response))
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                raise InvalidResponse("invalid JSON") from error
            entries = parse_history(data, repository)
            self._store_history(repository, response.header("ETag"), entries)
            log.info("github.history repo=%s releases=%d", repository, len(entries))
            return HistoryResult(entries, False, self.clock())
        except GitHubError as error:
            log.warning("github.history_failed repo=%s error=%s cached=%s", repository, error, cached is not None)
            if cached is not None:
                return HistoryResult(cached.entries, True, cached.fetched_at, error)
            return HistoryResult([], False, None, error)


@dataclass(frozen=True)
class HistoryEntry:
    """One published release of an application, as written on GitHub (never invented)."""

    version: str
    tag: str
    name: str
    published_at: str
    body: str
    prerelease: bool
    html_url: str
    # The files of that release (same rules as the latest one); empty for a history cached by ReefKit 1.3.0.
    assets: tuple[AssetInfo, ...] = ()

    def release(self) -> ReleaseInfo | None:
        """An official release ReefKit may install from: a strict ``vX.Y.Z`` tag, not a pre-release, with files."""
        version = versions.version_from_tag(self.tag)
        if version is None or self.prerelease or not self.assets:
            return None
        return ReleaseInfo(
            self.tag, version, self.name, self.body, self.published_at, self.html_url, self.prerelease, self.assets
        )


@dataclass
class HistoryResult:
    entries: list[HistoryEntry]
    from_cache: bool
    fetched_at: float | None
    error: GitHubError | None = None


def history_version(tag: str) -> str | None:
    """``v1.2`` / ``v1.2.1`` / ``2.0.0`` / ``v0.4.0-beta.1`` -> comparable version text; ``None`` otherwise."""
    candidate = tag[1:] if tag[:1] in ("v", "V") else tag
    if not candidate or not all(char.isalnum() or char in ".-+" for char in candidate):
        return None
    return candidate if versions.parse(candidate) is not None else None


def parse_history(data: Any, repository: str | None = None) -> list[HistoryEntry]:
    """Published releases of a ``/releases`` list, newest version first (drafts and odd tags skipped).

    With ``repository`` the files of each release are kept too (what installing an older version needs).
    """
    if not isinstance(data, list):
        raise InvalidResponse("releases: list expected")
    entries = []
    for item in data:
        if not isinstance(item, dict) or item.get("draft"):
            continue
        tag = str(item.get("tag_name") or "")
        version = history_version(tag)
        if version is None:
            continue
        url = str(item.get("html_url") or "")
        try:
            assets = tuple(parse_assets(item.get("assets") or [], repository)) if repository else ()
        except (InvalidResponse, TypeError, ValueError):
            assets = ()  # one odd file never hides the release from the list, it only cannot be installed
        entries.append(
            HistoryEntry(
                version=version,
                tag=tag,
                name=str(item.get("name") or tag),
                published_at=str(item.get("published_at") or ""),
                body=str(item.get("body") or ""),
                prerelease=bool(item.get("prerelease")),
                html_url=url if url.startswith("https://github.com/") else "",
                assets=assets,
            )
        )
    return sort_history(entries)


def sort_history(entries: list[HistoryEntry]) -> list[HistoryEntry]:
    """Newest version first, by version order (1.10.0 after 1.9.0), never by text."""
    usable = [entry for entry in entries if versions.parse(entry.version) is not None]
    return sorted(usable, key=lambda e: (versions.parse(e.version), e.published_at), reverse=True)


def _history_to_dict(entries: list[HistoryEntry]) -> list[dict[str, Any]]:
    return [asdict(entry) for entry in entries]


def _history_from_dict(data: dict[str, Any]) -> HistoryEntry:
    return HistoryEntry(**{**data, "assets": tuple(AssetInfo(**asset) for asset in data.get("assets") or [])})


def pick_release(data: Any, repository: str) -> ReleaseInfo:
    """Newest non-draft release of a ``/releases`` list, prereleases included (future beta channel)."""
    if not isinstance(data, list):
        raise InvalidResponse("releases: list expected")
    candidates = []
    for item in data:
        try:
            release = parse_release(item, repository)
        except InvalidResponse:
            continue
        candidates.append(release)
    if not candidates:
        raise ReleaseNotFound(repository)
    return max(candidates, key=lambda release: versions.parse(release.version))
