"""Local usage statistics: a few counters kept on this PC and never sent anywhere (no Qt, no network).

``usage.json`` only holds numbers: what ReefKit did, per kind of event, how many days it was used and the day the
counting began. It never records a code, a path, a version, a name typed by the user or anything that identifies
the PC, and nothing reads it but the launcher's own statistics window. Counters change in memory; ``flush`` writes
the whole file at once (a timer and the shutdown call it), so a click never writes. The file is separate from
``settings.json`` and ``state.json``: resetting the counters touches neither the preferences nor the rewards.

The names in ``COUNTERS`` are the stable vocabulary of the file: a later feature (achievements, a summary) reads
``snapshot()`` and compares numbers, it does not need another store.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from reefkit_launcher.core.storage import read_json, write_json_atomic

log = logging.getLogger(__name__)

SCHEMA = 1
COUNTERS = (
    "launcher_opens",  # ReefKit started
    "installs",  # an application installed for the first time, successfully
    "updates",  # an installed application moved to a newer release, successfully
    "mascot_clicks",  # a click on a mascot that reacts
    "animations",  # an animation that really started (none while they are switched off)
    "variants_unlocked",  # mascot variants unlocked with a code
    "codes_used",  # valid secret codes entered, whatever they unlocked (the code itself is never kept)
)
MAX_VALUE = 10**9  # a counter never grows past what the window can show
MAX_APPLICATIONS = 64  # launches are kept for at most this many applications
MAX_ID_LENGTH = 64


@dataclass(frozen=True)
class Snapshot:
    """A consistent copy of the counters, safe to keep and to show."""

    since: str  # ISO date of the first counted event, "" while nothing was counted
    active_days: int  # distinct days with at least one counted event
    counters: dict[str, int]
    launches: dict[str, int]  # application id -> successful launches

    @property
    def launches_total(self) -> int:
        return sum(self.launches.values())


class Usage:
    """The counters. Every method may be called from any thread; none raises on a disk error."""

    def __init__(self, path: Path, *, enabled: bool = True) -> None:
        self.path = path
        self.enabled = enabled  # off: nothing is counted (what was counted stays until it is reset)
        self._lock = threading.RLock()
        self._dirty = False
        self._keep_file = False  # the file on disk is not ours to overwrite: unreadable, or from a newer ReefKit
        self._since = ""
        self._last_day = ""
        self._active_days = 0
        self._counters = dict.fromkeys(COUNTERS, 0)
        self._launches: dict[str, int] = {}
        self._load()

    # --- counting ---------------------------------------------------------------------------------------

    def count(self, name: str, amount: int = 1) -> None:
        if name not in self._counters:
            raise KeyError(name)
        with self._lock:
            if not self.enabled or amount <= 0:
                return
            self._touch()
            self._counters[name] = min(MAX_VALUE, self._counters[name] + amount)

    def launched(self, app_id: str) -> None:
        with self._lock:
            if not self.enabled or len(app_id) > MAX_ID_LENGTH:
                return
            if app_id not in self._launches and len(self._launches) >= MAX_APPLICATIONS:
                return
            self._touch()
            self._launches[app_id] = min(MAX_VALUE, self._launches.get(app_id, 0) + 1)

    def _touch(self) -> None:
        """Something is counted today: remember the first day, and count each day once (a clock set back adds none)."""
        today = date.today().isoformat()
        if not self._since:
            self._since = today
        if today > self._last_day:
            self._last_day = today
            self._active_days += 1
        self._dirty = True

    # --- reading ----------------------------------------------------------------------------------------

    def snapshot(self) -> Snapshot:
        with self._lock:
            return Snapshot(self._since, self._active_days, dict(self._counters), dict(self._launches))

    # --- persistence ------------------------------------------------------------------------------------

    def flush(self) -> bool:
        """Write the counters if anything changed; ``False`` when the write failed (the next flush tries again)."""
        with self._lock:
            if not self._dirty:
                return True
            if self._keep_file:
                return False  # counted in memory for this session; the numbers on disk are left as they were
            data = {
                "schema": SCHEMA,
                "since": self._since,
                "last_day": self._last_day,
                "active_days": self._active_days,
                "counters": self._counters,
                "launches": self._launches,
            }
            try:
                write_json_atomic(self.path, data)
            except OSError as error:
                log.warning("usage.save_failed error=%s", error)
                return False
            self._dirty = False
            return True

    def reset(self) -> bool:
        """Forget every counter (the preferences and the unlocks are not touched). The file is rewritten empty."""
        with self._lock:
            self._since = self._last_day = ""
            self._active_days = 0
            self._counters = dict.fromkeys(COUNTERS, 0)
            self._launches = {}
            self._dirty = True
            self._keep_file = False  # asked for: the file is rewritten empty
            return self.flush()

    def _load(self) -> None:
        try:
            data = read_json(self.path)
        except OSError as error:  # locked or unreadable: count from nothing, but never overwrite what we could not read
            log.warning("usage.unreadable error=%s", error)
            self._keep_file = True
            return
        if not isinstance(data, dict) or data.get("schema") != SCHEMA:
            # missing or corrupt (set aside by read_json): nothing is invented; a newer ReefKit's file is kept as is
            self._keep_file = isinstance(data, dict) and type(data.get("schema")) is int and data["schema"] > SCHEMA
            return

        def number(value: object) -> int | None:
            return min(value, MAX_VALUE) if type(value) is int and value >= 0 else None

        def day(value: object) -> str:
            try:
                return date.fromisoformat(value).isoformat() if isinstance(value, str) else ""
            except ValueError:
                return ""

        self._since, self._last_day = day(data.get("since")), day(data.get("last_day"))
        self._active_days = number(data.get("active_days")) or 0
        counters = data.get("counters")
        counters = counters if isinstance(counters, dict) else {}
        for name in COUNTERS:
            self._counters[name] = number(counters.get(name)) or 0
        launches = data.get("launches")
        launches = launches if isinstance(launches, dict) else {}
        for app_id, value in launches.items():
            amount = number(value)
            if not (isinstance(app_id, str) and len(app_id) <= MAX_ID_LENGTH and amount):
                continue
            if len(self._launches) < MAX_APPLICATIONS:
                self._launches[app_id] = amount
