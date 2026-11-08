"""Start a managed application in its own process and window."""

from __future__ import annotations

import logging
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

log = logging.getLogger(__name__)


class LaunchError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.user_message = message


def launch(executable: Path, arguments: Sequence[str] = (), popen=subprocess.Popen) -> int:
    """Start ``executable`` detached from the launcher; returns its PID.

    The argument list is passed as-is (no shell), so paths with spaces, apostrophes or accents are safe.
    The working directory is the executable's folder, as when started from Explorer.
    """
    if not executable.is_file():
        raise LaunchError(f"Exécutable introuvable : {executable}")
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_BREAKAWAY_FROM_JOB
    command = [str(executable), *arguments]
    try:
        process = popen(
            command,
            cwd=str(executable.parent),
            creationflags=flags,
            close_fds=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as error:
        if flags & getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0) and getattr(error, "winerror", None) == 5:
            # Some job objects forbid breakaway: retry inside the job.
            return launch_without_breakaway(command, executable, popen)
        log.error("launch.failed exe=%s error=%s", executable, error)
        raise LaunchError(f"Impossible de lancer l'application : {error.strerror or error}") from error
    log.info("launch.started exe=%s pid=%s", executable, process.pid)
    return process.pid


def launch_without_breakaway(command: list[str], executable: Path, popen) -> int:
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        process = popen(
            command,
            cwd=str(executable.parent),
            creationflags=flags,
            close_fds=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as error:
        raise LaunchError(f"Impossible de lancer l'application : {error.strerror or error}") from error
    return process.pid
