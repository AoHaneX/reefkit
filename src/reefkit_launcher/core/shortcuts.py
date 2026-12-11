"""Desktop shortcuts to installed applications (no Qt).

The ``.lnk`` file is written by Windows' own ``WScript.Shell`` object through PowerShell, launched from its
fixed system path with a constant script: the paths travel in environment variables, never inside the
command text, so a name or a folder can never be interpreted as code.
"""

from __future__ import annotations

import contextlib
import ctypes
import logging
import os
import re
import subprocess
import uuid
from collections.abc import Callable, Iterable
from pathlib import Path

from reefkit_launcher.core import windows

log = logging.getLogger(__name__)

FOLDERID_DESKTOP = "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}"
# Exit code when the name is already taken by a shortcut to something else: the caller tries another name.
NAME_TAKEN = 3
MAX_NAMES = 20
SCRIPT = (
    "$ErrorActionPreference = 'Stop'; "
    "$shell = New-Object -ComObject WScript.Shell; "
    "if (Test-Path -LiteralPath $env:REEFKIT_LINK) { "
    "$existing = $shell.CreateShortcut($env:REEFKIT_LINK).TargetPath; "
    "if ($existing -eq $env:REEFKIT_TARGET) { exit 0 }; "
    "if ($env:REEFKIT_OVERWRITE -ne '1') { exit 3 } }; "
    "$link = $shell.CreateShortcut($env:REEFKIT_LINK); "
    "$link.TargetPath = $env:REEFKIT_TARGET; "
    "$link.WorkingDirectory = $env:REEFKIT_WORKDIR; "
    "$link.IconLocation = $env:REEFKIT_TARGET + ',0'; "
    "$link.Description = $env:REEFKIT_DESCRIPTION; "
    "$link.Save()"
)


class ShortcutError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.user_message = message


def desktop_folder() -> Path:
    """The user's real Desktop folder (it may be redirected, e.g. to OneDrive)."""
    if windows.IS_WINDOWS:

        class GUID(ctypes.Structure):
            _fields_ = [("data", ctypes.c_byte * 16)]

        folder_id = GUID()
        folder_id.data[:] = uuid.UUID(FOLDERID_DESKTOP).bytes_le
        path = ctypes.c_wchar_p()
        shell32 = ctypes.WinDLL("shell32")
        if shell32.SHGetKnownFolderPath(ctypes.byref(folder_id), 0, None, ctypes.byref(path)) == 0:
            try:
                return Path(path.value)
            finally:
                ctypes.windll.ole32.CoTaskMemFree(path)
    return Path.home() / "Desktop"


def shortcut_name(display_name: str, number: int = 1) -> str:
    """A file name Windows accepts: reserved characters removed; ``number`` > 1 gives « Name (2).lnk »."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", display_name).strip(" .") or "Application"
    return f"{name}.lnk" if number == 1 else f"{name} ({number}).lnk"


def powershell() -> Path:
    root = os.environ.get("SYSTEMROOT", r"C:\Windows")
    return Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"


def create_desktop_shortcut(
    display_name: str,
    executable: Path,
    folder: Path | None = None,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    overwrite: bool = False,
) -> Path:
    """Create (or refresh) a desktop shortcut to ``executable``. Returns its path.

    ``<display_name>.lnk`` is refreshed when it already points at the same executable. A shortcut of that name
    to anything else is never overwritten: the next free « Name (2).lnk », « Name (3).lnk »… is used instead.
    """
    if not executable.is_file():
        raise ShortcutError("L'exécutable de l'application est introuvable.")
    desktop = folder or desktop_folder()
    desktop.mkdir(parents=True, exist_ok=True)
    command = [str(powershell()), "-NoProfile", "-NonInteractive", "-Command", SCRIPT]
    for number in range(1, MAX_NAMES + 1):
        target = desktop / shortcut_name(display_name, number)
        env = {
            **os.environ,
            "REEFKIT_LINK": str(target),
            "REEFKIT_TARGET": str(executable),
            "REEFKIT_WORKDIR": str(executable.parent),
            "REEFKIT_DESCRIPTION": f"Lancer {display_name}",
            "REEFKIT_OVERWRITE": "1" if overwrite else "0",
        }
        try:
            result = run(
                command,
                env=env,
                capture_output=True,
                timeout=30,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ShortcutError("Impossible de créer le raccourci.") from error
        if result.returncode == NAME_TAKEN:
            continue
        if result.returncode != 0:
            raise ShortcutError("Windows a refusé la création du raccourci.")
        log.info("shortcut.created name=%s", target.name)
        return target
    raise ShortcutError("Trop de raccourcis portent déjà ce nom sur le bureau.")


def start_menu_folder() -> Path:
    """ReefKit's own folder in the user's Start menu, so Windows search finds the installed apps."""
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "ReefKit"


def sync_start_menu_shortcut(display_name: str, executable: Path, folder: Path | None = None, **kwargs) -> Path:
    """Create or re-point ``<Start menu>\\ReefKit\\<name>.lnk`` (portable updates move the executable).

    The folder is ReefKit's own, so the link is overwritten without the numbering of desktop shortcuts.
    """
    return create_desktop_shortcut(display_name, executable, folder or start_menu_folder(), overwrite=True, **kwargs)


def prune_start_menu(keep: Iterable[str], folder: Path | None = None) -> None:
    """Delete the ``.lnk`` files of ReefKit's own Start menu folder that no application in ``keep`` owns.

    The folder is ReefKit's: anything else in it is a stale entry. The folder itself goes when it ends up empty.
    """
    folder = folder or start_menu_folder()
    if not folder.is_dir():
        return
    wanted = {shortcut_name(name).lower() for name in keep}
    for link in folder.glob("*.lnk"):
        if link.name.lower() not in wanted:
            link.unlink(missing_ok=True)
    with contextlib.suppress(OSError):  # not empty: rmdir refuses, which is the point
        folder.rmdir()
