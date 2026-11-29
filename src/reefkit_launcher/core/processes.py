"""Which ReefKit applications are running, and closing them on request (no Qt).

An instance belongs to an application only when its image path is exactly the executable of that
application's detected installation (canonical, case-insensitive Windows path). A process name alone is
never enough: another program called ``ShrimpIt.exe`` elsewhere on the disk is never counted nor closed.
Every action re-reads the process list and checks the creation time, so a PID reused by another process
is never touched.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from reefkit_launcher.core import windows
from reefkit_launcher.core.detection import Installation

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProcessInfo:
    pid: int
    executable: Path
    created: int  # creation time: together with the pid, a unique identity


@dataclass(frozen=True)
class ProcessProbe:
    """System access, injectable for tests (fake processes, never real user programs)."""

    snapshot: Callable[[], list[tuple[int, Path, int]]] = windows.process_snapshot
    post_close: Callable[[int, Path, int], int] = windows.post_close
    terminate: Callable[[int, Path, int], bool] = windows.terminate
    sleep: Callable[[float], None] = time.sleep


def _key(path: Path | str) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def instances(installations: dict[str, Installation | None], snapshot: Iterable[tuple[int, Path, int]]):
    """``{app_id: (ProcessInfo, …)}`` for every application with at least one running instance."""
    wanted = {_key(inst.executable): app_id for app_id, inst in installations.items() if inst is not None}
    found: dict[str, list[ProcessInfo]] = {}
    for pid, path, created in snapshot:
        app_id = wanted.get(_key(path))
        if app_id is not None:
            found.setdefault(app_id, []).append(ProcessInfo(pid, Path(path), created))
    return {app_id: tuple(sorted(items, key=lambda p: p.pid)) for app_id, items in found.items()}


@dataclass
class CloseResult:
    closed: list[ProcessInfo] = field(default_factory=list)
    remaining: list[ProcessInfo] = field(default_factory=list)  # still running after the grace period
    no_window: list[ProcessInfo] = field(default_factory=list)  # nothing to ask politely: needs force

    @property
    def complete(self) -> bool:
        return not self.remaining


def still_running(targets: Iterable[ProcessInfo], probe: ProcessProbe) -> list[ProcessInfo]:
    """The targets that still exist as the very same processes (pid, path and creation time)."""
    alive = {(pid, _key(path), created) for pid, path, created in probe.snapshot()}
    return [t for t in targets if (t.pid, _key(t.executable), t.created) in alive]


def close_gracefully(
    targets: Iterable[ProcessInfo],
    probe: ProcessProbe,
    timeout: float = 10.0,
    interval: float = 0.25,
) -> CloseResult:
    """Ask every target to close (``WM_CLOSE``), then wait up to ``timeout`` seconds.

    An application with unsaved work may show its own "save?" question: it then stays in ``remaining`` and
    the user decides. Processes that ended meanwhile simply count as closed. A process without a window
    cannot be asked: it goes straight to ``remaining`` (and ``no_window``), without waiting for it.
    """
    current = still_running(targets, probe)
    result = CloseResult(closed=[t for t in targets if t not in current])
    asked = []
    for target in current:
        if probe.post_close(target.pid, target.executable, target.created) == 0:
            result.no_window.append(target)
        else:
            asked.append(target)
    waited = 0.0
    pending = asked
    while pending and waited < timeout:
        probe.sleep(interval)
        waited += interval
        pending = still_running(pending, probe)
    result.closed += [t for t in asked if t not in pending]
    # A "windowless" target may also be one that just ended or is no longer the expected process.
    windowless = still_running(result.no_window, probe)
    result.closed += [t for t in result.no_window if t not in windowless]
    result.no_window = windowless
    result.remaining = pending + windowless
    log.info("processes.close requested=%d closed=%d remaining=%d", len(current), len(result.closed), len(pending))
    return result


def force_close(targets: Iterable[ProcessInfo], probe: ProcessProbe, timeout: float = 5.0) -> CloseResult:
    """Terminate targets that are still exactly the same processes. Only after an explicit confirmation."""
    current = still_running(targets, probe)
    result = CloseResult(closed=[t for t in targets if t not in current])
    refused = [t for t in current if not probe.terminate(t.pid, t.executable, t.created)]
    waited = 0.0
    pending = [t for t in current if t not in refused]
    while pending and waited < timeout:
        probe.sleep(0.25)
        waited += 0.25
        pending = still_running(pending, probe)
    result.closed += [t for t in current if t not in pending and t not in refused]
    result.remaining = pending + refused
    log.info("processes.force requested=%d remaining=%d", len(current), len(result.remaining))
    return result
