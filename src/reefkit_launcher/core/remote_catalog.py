"""Which catalogue the launcher uses: the signed official one online, its last valid copy, or the bundled one.

Preference order, always with a validated catalogue: remote copy (just fetched) > cached copy > bundled copy. A
network failure, an invalid file, a bad signature or a stale catalogue never raises: the previous choice stays.

A second signed file, ``secrets.json`` next to the catalogue, may add codes, mascot variants and hidden
applications (see ``reef_secrets``); it is adopted by the same rules and never blocks the catalogue. A third,
``animations.json`` (see ``animations``), says what a click on each mascot variant plays and brings those files.

The official catalogue lives in the public repository ``AoHaneX/reefkit-catalog`` (see ``docs/CATALOGUE.md``). It is
adopted only when ``catalog.json.sig`` verifies against a public key embedded here, and never when it is older than
the copy already known (``updated``, then ``revision``): a replayed old file cannot take applications back. A custom
catalogue (the advanced setting) goes through the same validation but has no signature to check. Everything is
written atomically; the catalogue is cached with the exact bytes that were signed.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import struct
import threading
from collections.abc import Callable, Collection, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from reefkit_launcher import __version__
from reefkit_launcher.core import ed25519, storage, versions
from reefkit_launcher.core.animations import AnimationBook, Behaviour, check_media, parse_animations, usable
from reefkit_launcher.core.catalog import (
    MAX_ICON_BYTES,
    Catalog,
    CatalogError,
    load_file,
    parse_catalog,
    remote_url_allowed,
)
from reefkit_launcher.core.http import MAX_PARALLEL_REQUESTS, NetworkError, Transport
from reefkit_launcher.core.reef_secrets import SecretBook, SecretsError, parse_secrets

log = logging.getLogger(__name__)

OFFICIAL_CATALOG_URL = "https://raw.githubusercontent.com/AoHaneX/reefkit-catalog/published/catalog.json"
# Public keys allowed to sign the official catalogue, by identifier: a new key is added before the old one is
# retired, so launchers already installed keep working through a rotation. The private keys never leave the
# maintainer (see docs/CATALOGUE.md).
TRUSTED_KEYS = {"reefkit-2026": "908ef29410b9541f6ac414aa7ab2db355077156fb4e758d0d13448dec9a7876b"}
MAX_CATALOG_SIZE = 2 * 1024 * 1024
MAX_ICON_PIXELS = 2048  # the mascots are 256 px, one existing one is 1254 px
_PNG = b"\x89PNG\r\n\x1a\n"
HEADERS = {"Accept": "application/json"}


class Rejected(Exception):
    """A remote catalogue that must not be adopted (the message is for the log and the settings page)."""


@dataclass(frozen=True)
class CatalogSource:
    url: str
    signed: bool  # the official catalogue must carry a valid signature; a custom one cannot have one


def source_for(official: bool, custom_url: str) -> CatalogSource | None:
    """The catalogue to fetch: the user's custom address, else the official one unless it is turned off."""
    if custom_url:
        return CatalogSource(custom_url, False)
    return CatalogSource(OFFICIAL_CATALOG_URL, True) if official else None


@dataclass(frozen=True)
class RefreshOutcome:
    catalog: Catalog
    refreshed: bool = False  # a remote copy answered and was accepted (or was confirmed unchanged)
    changed: bool = False  # the catalogue or its mascots differ from what was shown before
    error: str | None = None
    secrets: SecretBook | None = None  # the registry in use after this refresh
    # What each mascot variant plays after this refresh: only behaviours whose files are all there and intact.
    animations: dict[str, Behaviour] = field(default_factory=dict, compare=False)


def check_png(data: bytes) -> str | None:
    """Why ``data`` is not an acceptable mascot, or ``None``: size, PNG header and dimensions only."""
    if len(data) > MAX_ICON_BYTES:
        return "image trop volumineuse"
    if data[:8] != _PNG or data[12:16] != b"IHDR" or len(data) < 24:
        return "ce n'est pas un PNG"
    width, height = struct.unpack(">II", data[16:24])
    if not (0 < width <= MAX_ICON_PIXELS and 0 < height <= MAX_ICON_PIXELS):
        return "dimensions de l'image refusées"
    return None


def verify_signature(body: bytes, signature_file: bytes) -> None:
    """Raises :class:`Rejected` unless ``signature_file`` holds a valid signature of ``body`` by a trusted key."""
    try:
        data = json.loads(signature_file.decode("utf-8"))
        key = bytes.fromhex(TRUSTED_KEYS[data["keyId"]])
        signature = base64.b64decode(data["signature"], validate=True)
        valid = data["algorithm"] == "ed25519" and ed25519.verify(key, body, signature)
    except (ValueError, KeyError, TypeError, binascii.Error) as error:
        raise Rejected(f"signature illisible ou clé inconnue ({error})") from error
    if not valid:
        raise Rejected("signature invalide")


class CatalogStore:
    """Chooses the catalogue to use and keeps its cache (``<cache>/catalog``) up to date."""

    def __init__(
        self,
        bundled: Path,
        cache_dir: Path,
        source: CatalogSource | None = None,
        today=date.today,
        launcher_version: str = __version__,
        secrets_path: Path | None = None,
    ) -> None:
        self.secrets_bundled = secrets_path
        self.bundled_path = bundled
        self.dir = cache_dir / "catalog"
        self.source = source
        self.today = today
        self.launcher_version = launcher_version

    @property
    def catalog_path(self) -> Path:
        return self.dir / "catalog.json"

    @property
    def icons_dir(self) -> Path:
        return self.dir / "icons"

    @property
    def secrets_path(self) -> Path:
        return self.dir / "secrets.json"

    @property
    def animations_path(self) -> Path:
        return self.dir / "animations.json"

    @property
    def animations_dir(self) -> Path:
        return self.dir / "animations"

    # --- what is already known ---------------------------------------------------------------------

    def _meta(self) -> dict[str, Any]:
        meta = storage.read_json(self.dir / "meta.json")
        return meta if isinstance(meta, dict) else {}

    def _cached(self) -> Catalog | None:
        """The cached copy, only when it came from the current source and is intact (hash of the stored bytes)."""
        source = self.source
        if source is None:
            return None
        meta = self._meta()
        if meta.get("url") != source.url or meta.get("signed") != source.signed:
            return None
        try:
            body = self.catalog_path.read_bytes()
            if hashlib.sha256(body).hexdigest() != meta.get("sha256"):
                raise CatalogError("copie en cache altérée")
            return parse_catalog(json.loads(body.decode("utf-8")), "cache")
        except (OSError, ValueError, CatalogError) as error:
            log.warning("catalog.cache_invalid error=%s", error)
            return None

    def load_offline(self) -> Catalog:
        bundled = load_file(self.bundled_path, "bundled")
        cached = self._cached()
        return cached if cached is not None and not bundled.is_newer_than(cached) else bundled

    def bundled(self) -> Catalog:
        return load_file(self.bundled_path, "bundled")

    # --- fetching ------------------------------------------------------------------------------------

    def refresh(self, transport: Transport) -> RefreshOutcome:
        """Ask the remote catalogue, then its animations, for newer copies; on any failure keep what is in use
        (never raises)."""
        outcome = self._refresh_catalog(transport)
        return replace(outcome, animations=self._refresh_animations(transport, self.source))

    def _refresh_catalog(self, transport: Transport) -> RefreshOutcome:
        offline = self.load_offline()
        source = self.source
        secrets = self._refresh_secrets(transport, source)
        if source is None:
            return RefreshOutcome(offline, secrets=secrets)
        try:
            if not remote_url_allowed(source.url):
                raise Rejected("adresse de catalogue non autorisée")
            return self._fetch(transport, source, offline, secrets)
        except Exception as error:  # network, JSON, signature, validation: never fatal
            log.warning("catalog.remote_rejected url=%s error=%s", source.url, error)
            changed = False
            if not isinstance(error, NetworkError):  # refused, not unreachable: the signed secrets' pictures still come
                try:
                    changed = self._sync_icons(transport, source, offline, secrets)
                except Exception as sync_error:  # never fatal
                    log.warning("catalog.icons_failed error=%s", sync_error)
            return RefreshOutcome(offline, changed=changed, error=str(error) or type(error).__name__, secrets=secrets)

    def _fetch(
        self, transport: Transport, source: CatalogSource, offline: Catalog, secrets: SecretBook
    ) -> RefreshOutcome:
        headers = dict(HEADERS)
        etag = self._meta().get("etag")
        if offline.source == "cache" and etag:  # an unchanged answer (304) is only useful with a usable cache
            headers["If-None-Match"] = etag
        response = transport.get(source.url, headers)
        try:
            if response.status == 304 and offline.source == "cache":
                return self._finish(transport, source, offline, offline, secrets, adopted=False)
            if response.status != 200:
                raise Rejected(f"HTTP {response.status}")
            body = response.read(limit=MAX_CATALOG_SIZE)
            new_etag = response.header("ETag")
        finally:
            response.close()
        if len(body) > MAX_CATALOG_SIZE:
            raise Rejected("catalogue trop volumineux")
        if source.signed:
            verify_signature(body, self._get(transport, source.url + ".sig", 64 * 1024))
        remote = parse_catalog(json.loads(body.decode("utf-8")), "remote")
        if remote.minimum_launcher and versions.is_newer(remote.minimum_launcher, self.launcher_version):
            raise Rejected(f"ce catalogue demande ReefKit {remote.minimum_launcher} ou plus récent")
        if offline.is_newer_than(remote):
            raise Rejected(f"catalogue plus ancien ({remote.updated}) que celui déjà connu ({offline.updated})")
        if remote.updated > (self.today() + timedelta(days=1)).isoformat():
            raise Rejected(f"catalogue daté du futur ({remote.updated})")
        self._store(source, body, new_etag)
        log.info(
            "catalog.remote_adopted updated=%s revision=%d apps=%d",
            remote.updated,
            remote.revision,
            len(remote.applications),
        )
        return self._finish(transport, source, remote, offline, secrets, adopted=True)

    def _store(self, source: CatalogSource, body: bytes, etag: str | None) -> None:
        # The catalogue counts as cached only once meta.json matches its bytes, so a crash in between is harmless.
        try:
            storage.write_bytes_atomic(self.catalog_path, body)
            storage.write_json_atomic(
                self.dir / "meta.json",
                {"url": source.url, "signed": source.signed, "etag": etag, "sha256": hashlib.sha256(body).hexdigest()},
            )
        except OSError as error:  # the copy is valid: use it now, cache it next time
            log.warning("catalog.cache_write_failed error=%s", error)

    def _finish(
        self,
        transport: Transport,
        source: CatalogSource,
        catalog: Catalog,
        offline: Catalog,
        secrets: SecretBook,
        adopted: bool,
    ) -> RefreshOutcome:
        icons_changed = self._sync_icons(transport, source, catalog, secrets)
        changed = icons_changed or (adopted and catalog.raw != offline.raw)
        return RefreshOutcome(catalog, refreshed=True, changed=changed, secrets=secrets)

    def _get(self, transport: Transport, url: str, limit: int) -> bytes:
        response = transport.get(url, {})
        try:
            if response.status != 200:
                raise Rejected(f"HTTP {response.status} pour {url.rsplit('/', 1)[-1]}")
            data = response.read(limit=limit)
        finally:
            response.close()
        if len(data) > limit:
            raise Rejected(f"{url.rsplit('/', 1)[-1]} trop volumineux")
        return data

    def _signed_body(self, transport: Transport, url: str) -> bytes | None:
        """A signed manifest published next to the catalogue, signature checked; ``None`` when there is none (404)."""
        if not remote_url_allowed(url):
            raise Rejected("adresse non autorisée")
        response = transport.get(url, HEADERS)
        try:
            if response.status == 404:
                return None
            if response.status != 200:
                raise Rejected(f"HTTP {response.status}")
            body = response.read(limit=MAX_CATALOG_SIZE)
        finally:
            response.close()
        if len(body) > MAX_CATALOG_SIZE:
            raise Rejected("manifeste trop volumineux")
        verify_signature(body, self._get(transport, url + ".sig", 64 * 1024))
        return body

    # --- secrets ---------------------------------------------------------------------------------------

    def _bundled_secrets(self) -> SecretBook:
        if self.secrets_bundled is None:
            return SecretBook()
        try:
            return parse_secrets(json.loads(self.secrets_bundled.read_text(encoding="utf-8")), "bundled")
        except (OSError, ValueError) as error:  # a bonus feature: without its registry ReefKit still works
            log.error("secrets.bundled_unusable error=%s", error)
            return SecretBook()

    def _cached_secrets(self, bundled: SecretBook) -> SecretBook | None:
        """The signed manifest fetched earlier, only for the official source and while its bytes are intact."""
        if self.source is None or not self.source.signed or not self.secrets_path.is_file():
            return None
        try:
            meta = storage.read_json(self.dir / "secrets.meta.json")
            body = self.secrets_path.read_bytes()
            if not isinstance(meta, dict) or hashlib.sha256(body).hexdigest() != meta.get("sha256"):
                raise SecretsError("copie en cache altérée")
            return parse_secrets(json.loads(body.decode("utf-8")), "cache", bundled)
        except (OSError, ValueError) as error:  # SecretsError is a ValueError
            log.warning("secrets.cache_invalid error=%s", error)
            return None

    def load_secrets(self) -> SecretBook:
        """The bundled registry completed by the cached signed manifest (never less than the bundled one)."""
        bundled = self._bundled_secrets()
        cached = self._cached_secrets(bundled)
        return bundled.merged(cached) if cached is not None else bundled

    def _refresh_secrets(self, transport: Transport, source: CatalogSource | None) -> SecretBook:
        """Fetch ``secrets.json`` next to the official catalogue; on any failure keep the registry in use."""
        current = self.load_secrets()
        if source is None or not source.signed:
            return current
        url = source.url.rsplit("/", 1)[0] + "/secrets.json"
        try:
            body = self._signed_body(transport, url)
            if body is None:  # nothing published: keep what is in use
                return current
            # Against the bundled registry alone, as the cache is read at the next start: a manifest stands by itself.
            remote = parse_secrets(json.loads(body.decode("utf-8")), "remote", self._bundled_secrets())
            if remote.minimum_launcher and versions.is_newer(remote.minimum_launcher, self.launcher_version):
                raise Rejected(f"demande ReefKit {remote.minimum_launcher} ou plus récent")
            if remote.order < current.order:
                raise Rejected(f"plus ancien ({remote.updated}) que celui déjà connu ({current.updated})")
            if remote.updated > (self.today() + timedelta(days=1)).isoformat():
                raise Rejected(f"daté du futur ({remote.updated})")
            try:  # meta last: the copy counts as cached only once it matches its bytes
                storage.write_bytes_atomic(self.secrets_path, body)
                storage.write_json_atomic(self.dir / "secrets.meta.json", {"sha256": hashlib.sha256(body).hexdigest()})
            except OSError as error:  # the manifest is valid: use it now, cache it next time
                log.warning("secrets.cache_write_failed error=%s", error)
            return self._bundled_secrets().merged(remote)
        except Exception as error:  # network, JSON, signature, validation: never fatal
            log.warning("secrets.remote_rejected url=%s error=%s", url, error)
            return current

    # --- mascots ---------------------------------------------------------------------------------------

    def _sync_files(
        self,
        transport: Transport,
        base: str,
        wanted: Mapping[str, Any],
        directory: Path,
        check: Callable[[str, bytes], str | None],
    ) -> bool:
        """Download what ``wanted`` (file name -> object with ``sha256`` and ``size``) lists and ``directory`` lacks or
        holds altered, verified one by one (size, SHA-256 and ``check``); a bad one is skipped, never fatal.
        What is already there and intact is not downloaded again. Returns whether a file was written."""
        lock = threading.Lock()
        tally = {"fetched": 0, "silent": 0}  # two silent requests and nothing fetched: stop asking

        def sync(name: str, spec) -> bool:
            target = directory / name
            try:
                if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == spec.sha256:
                    return False
                with lock:
                    if tally["silent"] >= 2 and not tally["fetched"]:
                        return False
                data = self._get(transport, base + name, spec.size)
                with lock:
                    tally["fetched"] += 1
                problem = check(name, data)
                if len(data) != spec.size or hashlib.sha256(data).hexdigest() != spec.sha256:
                    problem = "taille ou empreinte différente du catalogue"
                if problem:
                    raise Rejected(problem)
                storage.write_bytes_atomic(target, data)
                return True
            except Exception as error:  # the bundled file, then nothing, stay as fallbacks
                if isinstance(error, NetworkError):
                    with lock:
                        tally["silent"] += 1
                log.warning("catalog.file_rejected name=%s error=%s", name, error)
                return False

        with ThreadPoolExecutor(MAX_PARALLEL_REQUESTS) as pool:  # one file each: no shared state
            return any(list(pool.map(lambda item: sync(*item), wanted.items())))

    def _sync_icons(
        self, transport: Transport, source: CatalogSource, catalog: Catalog, secrets: SecretBook | None = None
    ) -> bool:
        """Download the mascots this catalogue (and the signed secrets, hidden or not) declare, verified one by one;
        a bad one is skipped, never fatal."""
        base = source.url.rsplit("/", 1)[0] + "/assets/apps/"
        wanted = dict(secrets.icons) if secrets and source.signed else {}
        wanted |= {app.icon: catalog.icons[app.icon] for app in catalog.applications if app.icon in catalog.icons}
        changed = self._sync_files(transport, base, wanted, self.icons_dir, lambda _name, data: check_png(data))
        if self.icons_dir.is_dir():
            for stale in self.icons_dir.glob("*.png"):
                if stale.name not in wanted:
                    stale.unlink(missing_ok=True)
                    changed = True
        return changed

    # --- animations ------------------------------------------------------------------------------------

    def _cached_animations(self) -> AnimationBook | None:
        """The signed manifest fetched earlier, only for the official source and while its bytes are intact."""
        if self.source is None or not self.source.signed or not self.animations_path.is_file():
            return None
        try:
            meta = storage.read_json(self.dir / "animations.meta.json")
            body = self.animations_path.read_bytes()
            if not isinstance(meta, dict) or hashlib.sha256(body).hexdigest() != meta.get("sha256"):
                raise ValueError("copie en cache altérée")
            return parse_animations(json.loads(body.decode("utf-8")), "cache")
        except (OSError, ValueError) as error:  # AnimationsError is a ValueError
            log.warning("animations.cache_invalid error=%s", error)
            return None

    def load_animations(self) -> dict[str, Behaviour]:
        """What each mascot variant plays, from the cache alone (works offline): complete, intact behaviours only."""
        book = self._cached_animations()
        return usable(book, self.animations_dir) if book is not None else {}

    def _refresh_animations(self, transport: Transport, source: CatalogSource | None) -> dict[str, Behaviour]:
        """Fetch ``animations.json`` next to the official catalogue, then only the files that are missing or changed;
        on any failure keep what is in use. Never from a custom catalogue (it cannot be signed)."""
        current = self.load_animations()
        if source is None or not source.signed:
            return current
        url = source.url.rsplit("/", 1)[0] + "/animations.json"
        try:
            body = self._signed_body(transport, url)
            if body is None:  # nothing published: keep what is in use
                return current
            remote = parse_animations(json.loads(body.decode("utf-8")), "remote")
            known = self._cached_animations()
            if remote.minimum_launcher and versions.is_newer(remote.minimum_launcher, self.launcher_version):
                raise Rejected(f"demande ReefKit {remote.minimum_launcher} ou plus récent")
            if known is not None and remote.order < known.order:
                raise Rejected(f"plus ancien ({remote.updated}) que celui déjà connu ({known.updated})")
            if remote.updated > (self.today() + timedelta(days=1)).isoformat():
                raise Rejected(f"daté du futur ({remote.updated})")
            wanted = remote.needed()
            base = url.rsplit("/", 1)[0] + "/assets/animations/"
            self._sync_files(transport, base, wanted, self.animations_dir, check_media)
            ready = usable(remote, self.animations_dir)
            if known is not None and len(ready) < len(remote.interactions):
                # Nothing is replaced until the new files are all there: the animations in use keep playing offline.
                raise Rejected("fichiers manquants ou refusés, l'ancien manifeste reste en place")
            try:  # meta last: the copy counts as cached only once it matches its bytes
                storage.write_bytes_atomic(self.animations_path, body)
                storage.write_json_atomic(
                    self.dir / "animations.meta.json", {"sha256": hashlib.sha256(body).hexdigest()}
                )
            except OSError as error:  # the manifest is valid: use it now, cache it next time
                log.warning("animations.cache_write_failed error=%s", error)
            self._prune(self.animations_dir, wanted)
            return ready
        except Exception as error:  # network, JSON, signature, validation: never fatal
            log.warning("animations.remote_rejected url=%s error=%s", url, error)
            return current

    @staticmethod
    def _prune(directory: Path, keep: Collection[str]) -> None:
        """Delete what the manifest in use no longer lists (a file being played stays until the next refresh)."""
        for stale in directory.glob("*") if directory.is_dir() else ():
            if stale.is_file() and stale.name not in keep:
                try:
                    stale.unlink()
                except OSError as error:  # Windows will not delete a file that is open
                    log.warning("animations.prune_failed name=%s error=%s", stale.name, error)
