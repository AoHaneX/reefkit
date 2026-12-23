"""A launch point for a tool that does not change when the tool is updated.

A copy lives in ``Apps/<id>/versions/<X.Y.Z>/``, so its path changes with every update, and an AI assistant that stored
that path would break. ``<home>/bin/<id>`` is a directory junction (no admin right needed) that always points at the
current version folder: the stable executable is ``<home>/bin/<id>/<exe>``. Only a junction is ever replaced or removed
here, never a real folder, and removing it (``rmdir``) never touches the target.
"""

from __future__ import annotations

import _winapi
import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)


def link_path(bin_root: Path, app_id: str) -> Path:
    return bin_root / app_id


def stable_executable(bin_root: Path, app_id: str, executable_relative_path: str) -> Path:
    return link_path(bin_root, app_id) / executable_relative_path


def target_of(bin_root: Path, app_id: str) -> Path | None:
    """Where the link points now, or ``None`` when there is no link.

    The link is read, never followed: a process under Windows' RedirectionGuard (inherited from an installer) may
    read a junction but not traverse it, and ``realpath`` then raises.
    """
    link = link_path(bin_root, app_id)
    if not os.path.isjunction(link):
        return None
    return Path(os.readlink(link).removeprefix("\\\\?\\"))


def point(bin_root: Path, app_id: str, target: Path) -> bool:
    """Make ``bin/<id>`` point at ``target``. ``False`` (logged, never raised) when it cannot be done.

    shortcut: the link is removed then recreated, so a client starting in that instant fails once; Windows cannot
    swap a junction atomically. Retry on the next start of the client.
    """
    link = link_path(bin_root, app_id)
    try:
        if os.path.lexists(link):
            if not os.path.isjunction(link):
                log.warning("stable_path.refused app=%s reason=not_a_junction", app_id)
                return False
            if target_of(bin_root, app_id) == target.resolve():
                return True
            os.rmdir(link)
        bin_root.mkdir(parents=True, exist_ok=True)
        _winapi.CreateJunction(str(target.resolve()), str(link))
        return True
    except OSError as error:
        log.warning("stable_path.failed app=%s error=%s", app_id, type(error).__name__)
        return False


def remove(bin_root: Path, app_id: str) -> None:
    link = link_path(bin_root, app_id)
    if os.path.isjunction(link):
        try:
            os.rmdir(link)
        except OSError as error:
            log.warning("stable_path.remove_failed app=%s error=%s", app_id, type(error).__name__)
