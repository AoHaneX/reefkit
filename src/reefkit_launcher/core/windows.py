"""Thin wrappers over the Windows APIs the launcher needs (registry, processes, file versions).

Every function degrades to a harmless default on other platforms so the logic stays testable.
"""

from __future__ import annotations

import contextlib
import ctypes
import logging
import os
import re
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

log = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
SETUP_KEY = r"Software\BlueShrimp\ReefKit"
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


PACKAGES_KEY = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"


def package_root(name: str) -> Path | None:
    """The folder of an installed Microsoft Store package, from its name (without version or publisher)."""
    if not IS_WINDOWS:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PACKAGES_KEY) as packages:
            count = winreg.QueryInfoKey(packages)[0]
            names = sorted(n for n in (winreg.EnumKey(packages, i) for i in range(count)) if n.startswith(f"{name}_"))
    except OSError:
        return None
    values = read_registry_values(f"HKCU\\{PACKAGES_KEY}\\{names[-1]}") if names else None
    folder = (values or {}).get("PackageRootFolder")
    return Path(folder) if isinstance(folder, str) else None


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


def remove_user_uninstall_entry(app_id: str) -> bool:
    """Delete this user's Inno Setup uninstall entry for ``app_id`` (``{AppId}_is1`` under HKCU) only.

    Used once an application is really gone but its uninstaller left the entry behind, so that Windows
    no longer lists it. Machine-wide (HKLM) entries are never touched. Returns True if it was removed.
    """
    if not IS_WINDOWS or not re.fullmatch(r"\{[0-9A-F-]{36}\}", app_id):
        return False
    key = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{app_id}_is1"
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
    except FileNotFoundError:
        return False
    return True


# --- Start with Windows (per-user Run key, no administrator rights) ---------------------------------


def take_setup_request(app_id: str) -> bool:
    """Read and erase the installer's request to install ``app_id`` (see packaging/reefkit.iss)."""
    if not IS_WINDOWS:
        return False
    name = "InstallTools" if app_id == "reefkit-tools" else f"Install-{app_id}"  # first name kept since 1.2.0
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, SETUP_KEY, 0, winreg.KEY_SET_VALUE) as handle:
            winreg.DeleteValue(handle, name)  # fails when there is none
    except OSError:
        return False
    return True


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


PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_TERMINATE = 0x0001
SYNCHRONIZE = 0x00100000
WM_CLOSE = 0x0010


def _kernel32():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4)]
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    return kernel32


def _identity(kernel32, handle) -> tuple[Path, int] | None:
    """Image path and creation time (100 ns ticks) of an open process handle."""
    buffer = ctypes.create_unicode_buffer(32768)
    length = wintypes.DWORD(len(buffer))
    if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(length)):
        return None
    created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
    if not kernel32.GetProcessTimes(
        handle, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel), ctypes.byref(user)
    ):
        return None
    return Path(buffer.value), (created.dwHighDateTime << 32) | created.dwLowDateTime


def process_snapshot() -> list[tuple[int, Path, int]]:
    """``(pid, image path, creation time)`` of every process this user can query.

    The creation time makes the triple a stable identity: a PID reused by another program never matches.
    """
    if not IS_WINDOWS:
        return []
    psapi, kernel32 = ctypes.WinDLL("psapi"), _kernel32()
    size = 4096
    while True:
        pids = (wintypes.DWORD * size)()
        needed = wintypes.DWORD()
        if not psapi.EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(needed)):
            raise ProcessListUnavailable("EnumProcesses failed")
        if needed.value < ctypes.sizeof(pids):
            break
        size *= 2
    found = []
    for pid in pids[: needed.value // ctypes.sizeof(wintypes.DWORD)]:
        if not pid:
            continue
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            continue  # other session or protected process: never offered for closing
        try:
            identity = _identity(kernel32, handle)
        finally:
            kernel32.CloseHandle(handle)
        if identity is not None:
            found.append((int(pid), identity[0], identity[1]))
    return found


def post_close(pid: int, executable: Path, created: int) -> int:
    """Ask a process to close like its window's ✕ button does (``WM_CLOSE`` to its visible top-level windows).

    Only if it still is exactly the expected process (same image and creation time). Its handle stays open
    while the windows are enumerated and the requests posted: Windows never reuses the PID of a process
    someone holds a handle to, so the request cannot reach another program.

    Returns the number of windows that received the request; ``0`` means the process has no window to close
    (or is no longer the expected one).
    """
    if not IS_WINDOWS:
        return 0
    kernel32 = _kernel32()
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, pid)
    if not handle:
        return 0
    try:
        if not _is_expected(kernel32, handle, executable, created):
            return 0
        return _post_close_windows(pid)
    finally:
        kernel32.CloseHandle(handle)


def _is_expected(kernel32, handle, executable: Path, created: int) -> bool:
    identity = _identity(kernel32, handle)
    if identity is None or identity[1] != created:
        return False
    return os.path.normcase(str(identity[0])) == os.path.normcase(str(executable))


def _post_close_windows(pid: int) -> int:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    gw_owner = 4
    windows: list[int] = []

    def collect(hwnd, _lparam):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd) and not user32.GetWindow(hwnd, gw_owner):
            windows.append(hwnd)
        return True

    user32.EnumWindows(callback_type(collect), 0)
    for hwnd in windows:
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
    return len(windows)


def terminate(pid: int, executable: Path, created: int) -> bool:
    """Force a process to stop, only if it still is exactly the expected one (same image and creation time)."""
    if not IS_WINDOWS:
        return False
    kernel32 = _kernel32()
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_TERMINATE | SYNCHRONIZE, False, pid)
    if not handle:
        return False
    try:
        if not _is_expected(kernel32, handle, executable, created):
            return False
        return bool(kernel32.TerminateProcess(handle, 1))
    finally:
        kernel32.CloseHandle(handle)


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


def reveal(path: Path) -> None:
    """Open Explorer on the folder of ``path`` with the file selected."""
    if IS_WINDOWS:
        subprocess.Popen(f'explorer /select,"{path}"')  # our own file, and a Windows path cannot hold a quote


def open_folder(path: Path) -> None:
    if IS_WINDOWS:
        os.startfile(path)  # noqa: S606 - opens Explorer on a folder we own
