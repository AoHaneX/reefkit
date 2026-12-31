"""Persistent launcher settings and installation state (JSON files written atomically)."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import threading
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


READ_ATTEMPTS = 5
READ_RETRY_DELAY = 0.2  # seconds
WRITE_ATTEMPTS = 5


def write_text_atomic(path: Path, text: str) -> None:
    """Write through a temporary file then rename, so a reader never sees half a file.

    The temporary name is unique per process and thread (two workers may write the same cache file), and the
    rename is retried while an antivirus or a backup tool briefly holds the target. Raises ``OSError`` if it
    still fails; the temporary file is then removed.
    """
    _write_atomic(path, lambda temporary: temporary.write_text(text, encoding="utf-8"))


def write_bytes_atomic(path: Path, data: bytes) -> None:
    """Same as :func:`write_text_atomic` for exact bytes (a signed catalogue, a downloaded image)."""
    _write_atomic(path, lambda temporary: temporary.write_bytes(data))


def _write_atomic(path: Path, write) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        write(temporary)
        for attempt in range(WRITE_ATTEMPTS):
            try:
                temporary.replace(path)
                return
            except PermissionError:
                if attempt == WRITE_ATTEMPTS - 1:
                    raise
                time.sleep(READ_RETRY_DELAY)
    finally:
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)


def write_json_atomic(path: Path, data: Any) -> None:
    write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=2))


def read_json(path: Path) -> Any:
    """Return the decoded file, or None when it is missing or corrupt (a corrupt file is set aside).

    A file that cannot be read (locked by an antivirus or a backup tool) is retried, then the error is
    raised: treating it as corrupt would set aside a valid file and the next save would lose its content.
    """
    for attempt in range(READ_ATTEMPTS):
        try:
            text = path.read_text(encoding="utf-8")
            break
        except FileNotFoundError:
            return None
        except UnicodeDecodeError as error:
            return _set_aside(path, error)
        except OSError as error:
            if attempt == READ_ATTEMPTS - 1:
                log.error("storage.unreadable path=%s error=%s", path, error)
                raise
            time.sleep(READ_RETRY_DELAY)
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        return _set_aside(path, error)


def _set_aside(path: Path, error: Exception) -> None:
    log.warning("storage.corrupt path=%s error=%s", path, error)
    backup = path.with_suffix(path.suffix + ".corrupt")
    with contextlib.suppress(OSError):
        path.replace(backup)
    return None


@dataclass
class Settings:
    """User preferences. "Start with Windows" is not stored here: the registry is the source of truth."""

    check_updates_automatically: bool = True
    install_updates_automatically: bool = False
    start_minimized: bool = False
    close_to_tray: bool = False
    remote_catalog_url: str = ""  # a custom catalogue (advanced); empty: the official one
    official_catalog: bool = True  # fetch the signed official catalogue; off: only the one shipped with ReefKit
    catalog_last_refresh: str = ""  # ISO 8601, local time: last time a remote catalogue answered and was accepted
    last_check: str = ""  # ISO 8601, local time
    window_geometry: str = ""  # base64 QByteArray
    tray_hint_shown: bool = False
    app_order: list = field(default_factory=list)  # sidebar order: catalogue ids, see library.ordered_ids
    assistant_files: dict = field(default_factory=dict)  # assistant key -> configuration file chosen by hand
    assistant_groups_closed: list = field(default_factory=list)  # folded groups of the assistant cards
    requested_installs: list = field(default_factory=list)  # ticked in the installer, until downloadable
    assistants_offered: bool = False  # the first installation of ReefKit Tools proposed to connect them
    tool_suggestions: bool = True  # suggest ReefKit Tools after installing a compatible application
    tool_suggestion_after: str = ""  # ISO date: « Plus tard » was chosen, stay quiet until then
    favorites: list = field(default_factory=list)  # starred application ids, kept when one is uninstalled
    favorites_first: bool = False  # the library lists the favourites before the others
    mascot_animations: bool = True  # a click on a mascot plays its animation
    sound_effects: bool = True  # the mascots' sounds
    sound_volume: int = 100  # 0-100, ReefKit's own effects only: the Windows volume is never touched
    usage_statistics: bool = True  # count what ReefKit does in usage.json (local only, see core/usage.py)

    @classmethod
    def load(cls, path: Path) -> Settings:
        data = read_json(path)
        if not isinstance(data, dict):
            return cls()
        known = {item.name: item for item in fields(cls)}
        values = {}
        for name, value in data.items():
            default = getattr(cls(), name, None) if name in known else None
            if name in known and type(value) is type(default):
                values[name] = value
        if data.get("tool_install_requested") is True:  # 1.2.0: a ReefKit Tools request still waiting
            values.setdefault("requested_installs", ["reefkit-tools"])
        return cls(**values)

    def save(self, path: Path) -> None:
        write_json_atomic(path, asdict(self))

    @classmethod
    def defaults(cls) -> Settings:
        return cls()


# Release channel of an installation: the public releases, or a test build from a developer repository.
STABLE = "stable"
DEVELOPMENT = "development"


@dataclass
class PreviousVersion:
    version: str | None
    directory: str
    channel: str = STABLE


@dataclass
class InstallRecord:
    """What the launcher knows about one application on this PC.

    ``kind``: ``portable`` (extracted by ReefKit under Apps/), ``installer`` (Inno Setup, detected through
    the uninstall key) or ``manual`` (an executable chosen by the user). A record alone never proves an
    installation: :mod:`detection` always checks that ``executable`` exists.
    """

    kind: str
    executable: str
    version: str | None = None
    directory: str = ""
    installed_at: str = ""
    previous: PreviousVersion | None = None
    channel: str = STABLE

    @property
    def development(self) -> bool:
        return self.channel == DEVELOPMENT

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> InstallRecord | None:
        try:
            previous = data.get("previous")
            return cls(
                kind=str(data["kind"]),
                executable=str(data["executable"]),
                version=data.get("version"),
                directory=str(data.get("directory", "")),
                installed_at=str(data.get("installed_at", "")),
                previous=PreviousVersion(**previous) if isinstance(previous, dict) else None,
                channel=DEVELOPMENT if data.get("channel") == DEVELOPMENT else STABLE,
            )
        except (KeyError, TypeError):
            return None


@dataclass
class LauncherState:
    installs: dict[str, InstallRecord] = field(default_factory=dict)
    seen_notes: dict[str, str] = field(default_factory=dict)  # app id -> version whose notes were viewed
    notified: dict[str, str] = field(default_factory=dict)  # app id -> version already announced
    postponed: dict[str, str] = field(default_factory=dict)  # app id -> version whose update is deferred
    mascots: dict[str, str] = field(default_factory=dict)  # app id -> chosen mascot variant (absent: the official one)
    unlocked: dict[str, str] = field(default_factory=dict)  # reward id -> ISO date it was unlocked (never pruned)
    news_seen: dict[str, str] = field(default_factory=dict)  # app id -> what its page showed, see core/news.py
    news_ready: bool = False  # news_seen was recorded once: before that, everything known counts as seen


class StateStore:
    """Thread-safe access to ``state.json``; every change is saved immediately."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.RLock()
        self.state = self._load()

    def _load(self) -> LauncherState:
        data = read_json(self.path)
        if not isinstance(data, dict):
            return LauncherState()
        installs = {}
        for app_id, raw in (data.get("installs") or {}).items():
            record = InstallRecord.from_dict(raw) if isinstance(raw, dict) else None
            if record:
                installs[app_id] = record

        def strings(name: str) -> dict[str, str]:
            raw = data.get(name) or {}
            return {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}

        return LauncherState(
            installs,
            strings("seen_notes"),
            strings("notified"),
            strings("postponed"),
            strings("mascots"),
            strings("unlocked"),
            strings("news_seen"),
            "news_seen" in data,
        )

    def save(self) -> None:
        with self._lock:
            data = {
                "installs": {app_id: asdict(record) for app_id, record in self.state.installs.items()},
                "seen_notes": self.state.seen_notes,
                "notified": self.state.notified,
                "postponed": self.state.postponed,
                "mascots": self.state.mascots,
                "unlocked": self.state.unlocked,
                "news_seen": self.state.news_seen,
            }
            write_json_atomic(self.path, data)

    def record(self, app_id: str) -> InstallRecord | None:
        with self._lock:
            return self.state.installs.get(app_id)

    def set_record(self, app_id: str, record: InstallRecord | None) -> None:
        with self._lock:
            if record is None:
                self.state.installs.pop(app_id, None)
            else:
                self.state.installs[app_id] = record
            self.save()

    def choose_mascots(self, choices: dict[str, str | None]) -> None:
        """Set several mascot choices with one write (``None``: back to the official one); a write that fails
        leaves the choices as they were and raises ``OSError``."""
        with self._lock:
            before = dict(self.state.mascots)
            for app_id, variant_id in choices.items():
                if variant_id is None:
                    self.state.mascots.pop(app_id, None)
                else:
                    self.state.mascots[app_id] = variant_id
            try:
                self.save()
            except OSError:
                self.state.mascots.clear()
                self.state.mascots.update(before)
                raise

    def record_news(self, tokens: dict[str, str]) -> None:
        """Store several news tokens with one write and note that the first run was recorded."""
        with self._lock:
            self.state.news_seen.update(tokens)
            self.state.news_ready = True
            self.save()

    def mark(self, mapping: str, app_id: str, version: str | None) -> None:
        with self._lock:
            target: dict[str, str] = getattr(self.state, mapping)
            if version is None:
                target.pop(app_id, None)
            else:
                target[app_id] = version
            self.save()
