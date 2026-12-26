"""Which catalogue the launcher uses: the signed official one online, its last valid copy, or the bundled one.

Preference order, always with a validated catalogue: remote copy (just fetched) > cached copy > bundled copy. A
network failure, an invalid file, a bad signature or a stale catalogue never raises: the previous choice stays.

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
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from reefkit_launcher import __version__
from reefkit_launcher.core import ed25519, storage, versions
from reefkit_launcher.core.catalog import (
    MAX_ICON_BYTES,
    Catalog,
    CatalogError,
    load_file,
    parse_catalog,
    remote_url_allowed,
)
from reefkit_launcher.core.http import MAX_PARALLEL_REQUESTS, NetworkError, Transport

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
    ) -> None:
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
        """Ask the remote catalogue for a newer copy; on any failure keep the offline one (never raises)."""
        offline = self.load_offline()
        source = self.source
        if source is None:
            return RefreshOutcome(offline)
        try:
            if not remote_url_allowed(source.url):
                raise Rejected("adresse de catalogue non autorisée")
            return self._fetch(transport, source, offline)
        except Exception as error:  # network, JSON, signature, validation: never fatal
            log.warning("catalog.remote_rejected url=%s error=%s", source.url, error)
            return RefreshOutcome(offline, error=str(error) or type(error).__name__)

    def _fetch(self, transport: Transport, source: CatalogSource, offline: Catalog) -> RefreshOutcome:
        headers = dict(HEADERS)
        etag = self._meta().get("etag")
        if offline.source == "cache" and etag:  # an unchanged answer (304) is only useful with a usable cache
            headers["If-None-Match"] = etag
        response = transport.get(source.url, headers)
        try:
            if response.status == 304 and offline.source == "cache":
                return self._finish(transport, source, offline, offline, adopted=False)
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
        return self._finish(transport, source, remote, offline, adopted=True)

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
        self, transport: Transport, source: CatalogSource, catalog: Catalog, offline: Catalog, adopted: bool
    ) -> RefreshOutcome:
        icons_changed = self._sync_icons(transport, source, catalog)
        changed = icons_changed or (adopted and catalog.raw != offline.raw)
        return RefreshOutcome(catalog, refreshed=True, changed=changed)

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

    # --- mascots ---------------------------------------------------------------------------------------

    def _sync_icons(self, transport: Transport, source: CatalogSource, catalog: Catalog) -> bool:
        """Download the mascots this catalogue declares, verified one by one; a bad one is skipped, never fatal."""
        base = source.url.rsplit("/", 1)[0] + "/assets/apps/"
        wanted = {app.icon: catalog.icons[app.icon] for app in catalog.applications if app.icon in catalog.icons}
        lock = threading.Lock()
        tally = {"fetched": 0, "silent": 0}  # two silent requests and nothing fetched: stop asking

        def sync(name: str, spec) -> bool:
            target = self.icons_dir / name
            try:
                if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == spec.sha256:
                    return False
                with lock:
                    if tally["silent"] >= 2 and not tally["fetched"]:
                        return False
                data = self._get(transport, base + name, spec.size)
                with lock:
                    tally["fetched"] += 1
                problem = check_png(data)
                if len(data) != spec.size or hashlib.sha256(data).hexdigest() != spec.sha256:
                    problem = "taille ou empreinte différente du catalogue"
                if problem:
                    raise Rejected(problem)
                storage.write_bytes_atomic(target, data)
                return True
            except Exception as error:  # the bundled mascot, then the monogram, stay as fallbacks
                if isinstance(error, NetworkError):
                    with lock:
                        tally["silent"] += 1
                log.warning("catalog.icon_rejected name=%s error=%s", name, error)
                return False

        with ThreadPoolExecutor(MAX_PARALLEL_REQUESTS) as pool:  # one file per mascot: no shared state
            changed = any(list(pool.map(lambda item: sync(*item), wanted.items())))
        if self.icons_dir.is_dir():
            for stale in self.icons_dir.glob("*.png"):
                if stale.name not in wanted:
                    stale.unlink(missing_ok=True)
                    changed = True
        return changed
