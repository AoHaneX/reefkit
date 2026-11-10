"""Thin wrappers over the Windows APIs the launcher needs (registry, processes, file versions).

Every function degrades to a harmless default on other platforms so the logic stays testable.
"""

from __future__ import annotations

import contextlib
import ctypes
import logging
import os
import sys
from ctypes import wintypes
from pathlib import Path

log = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"

if IS_WINDOWS:
    import winreg


def expand(path: str) -> str:
    """Expand ``%VAR%`` references (``%LOCALAPPDATA%\\Programs\\...``)."""
    return os.path.expandvars(path)


def _split_key(key: str):
    hive_name, _, subkey = key.partition("\\")
    hives = {
        "HKCU": winreg.HKEY_CURRENT_USER,
        "HKEY_CURRENT_USER": winreg.HKEY_CURRENT_USER,
        "HKLM": winreg.HKEY_LOCAL_MACHINE,
        "HKEY_LOCAL_MACHINE": winreg.HKEY_LOCAL_MACHINE,
    }
    return hives[hive_name.upper()], subkey


def read_registry_values(key: str) -> dict[str, object] | None:
    """All values of ``HKCU\\...`` or ``HKLM\\...`` (64- then 32-bit view); ``None`` when absent."""
    if not IS_WINDOWS:
        return None
    hive, subkey = _split_key(key)
    views = [winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY] if hive == winreg.HKEY_LOCAL_MACHINE else [0]
    for view in views:
        try:
            with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ | view) as handle:
                values = {}
                index = 0
                while True:
                    try:
                        name, value, _ = winreg.EnumValue(handle, index)
                    except OSError:
                        break
                    values[name] = value
                    index += 1
                return values
        except OSError:
            continue
    return None


def uninstall_entries(app_id: str, declared_key: str) -> list[dict[str, object]]:
    """Inno Setup uninstall entries for ``app_id``: the declared key, then the other hive."""
    suffix = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{app_id}_is1"
    keys = [declared_key, f"HKCU\\{suffix}", f"HKLM\\{suffix}"]
    found, seen = [], set()
    for key in keys:
        if key.upper() in seen:
            continue
        seen.add(key.upper())
        values = read_registry_values(key)
        if values:
            found.append(values)
    return found


# --- Start with Windows (per-user Run key, no administrator rights) ---------------------------------


def get_run_entry(name: str) -> str | None:
    values = read_registry_values(f"HKCU\\{RUN_KEY}") or {}
    value = values.get(name)
    return str(value) if value else None


def startup_disabled_by_user(name: str) -> bool:
    """True when the entry was disabled in Task Manager / Settings > Apps > Startup."""
    values = read_registry_values(f"HKCU\\{STARTUP_APPROVED_KEY}") or {}
    data = values.get(name)
    return isinstance(data, bytes | bytearray) and len(data) > 0 and data[0] % 2 == 1


def set_run_entry(name: str, command: str | None) -> None:
    """Create or (``command=None``) delete the HKCU Run value; also clears a Task Manager "disabled" flag."""
    if not IS_WINDOWS:
        return
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as handle:
        if command is None:
            with contextlib.suppress(FileNotFoundError):
                winreg.DeleteValue(handle, name)
        else:
            winreg.SetValueEx(handle, name, 0, winreg.REG_SZ, command)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_APPROVED_KEY, 0, winreg.KEY_SET_VALUE) as handle:
            winreg.DeleteValue(handle, name)
    except OSError:
        pass


# --- Processes ------------------------------------------------------------------------------------


def running_executables() -> list[Path]:
    """Full image paths of the processes this user can query."""
    if not IS_WINDOWS:
        return []
    psapi, kernel32 = ctypes.WinDLL("psapi"), ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    size = 4096
    while True:
        pids = (wintypes.DWORD * size)()
        needed = wintypes.DWORD()
        if not psapi.EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(needed)):
            raise ProcessListUnavailable("EnumProcesses failed")
        if needed.value < ctypes.sizeof(pids):
            break
        size *= 2
    query_limited = 0x1000
    paths = []
    for pid in pids[: needed.value // ctypes.sizeof(wintypes.DWORD)]:
        if not pid:
            continue
        handle = kernel32.OpenProcess(query_limited, False, pid)
        if not handle:
            continue
        try:
            buffer = ctypes.create_unicode_buffer(32768)
            length = wintypes.DWORD(len(buffer))
            if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(length)):
                paths.append(Path(buffer.value))
        finally:
            kernel32.CloseHandle(handle)
    return paths


class ProcessListUnavailable(OSError):
    """Windows could not list the running processes: callers must assume an application may be open."""


def processes_in(folder: Path, executables: list[Path] | None = None) -> list[Path]:
    """Running executables located inside ``folder`` (case-insensitive, Windows semantics)."""
    root = os.path.normcase(os.path.abspath(folder))
    found = []
    for exe in running_executables() if executables is None else executables:
        candidate = os.path.normcase(os.path.abspath(exe))
        if candidate == root or candidate.startswith(root.rstrip("\\/") + os.sep):
            found.append(exe)
    return found


# --- File version -----------------------------------------------------------------------------------


def file_version(path: Path) -> str | None:
    """``FileVersion`` of an executable's VERSIONINFO (``1.2.0.0``), or ``None``."""
    if not IS_WINDOWS:
        return None
    version = ctypes.WinDLL("version")
    version.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    version.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    version.VerQueryValueW.argtypes = [
        ctypes.c_void_p,
        wintypes.LPCWSTR,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.UINT),
    ]
    size = version.GetFileVersionInfoSizeW(str(path), None)
    if not size:
        return None
    data = ctypes.create_string_buffer(size)
    if not version.GetFileVersionInfoW(str(path), 0, size, data):
        return None
    pointer, length = ctypes.c_void_p(), wintypes.UINT()
    if not version.VerQueryValueW(data, "\\", ctypes.byref(pointer), ctypes.byref(length)) or not length.value:
        return None

    class FixedFileInfo(ctypes.Structure):
        _fields_ = [
            ("signature", wintypes.DWORD),
            ("struc_version", wintypes.DWORD),
            ("file_version_ms", wintypes.DWORD),
            ("file_version_ls", wintypes.DWORD),
        ]

    info = ctypes.cast(pointer, ctypes.POINTER(FixedFileInfo)).contents
    if info.signature != 0xFEEF04BD:
        return None
    ms, ls = info.file_version_ms, info.file_version_ls
    return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"


def open_folder(path: Path) -> None:
    if IS_WINDOWS:
        os.startfile(path)  # noqa: S606 - opens Explorer on a folder we own
