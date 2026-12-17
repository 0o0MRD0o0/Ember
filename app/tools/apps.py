"""Installed-program inventory and proper uninstall through the app's own uninstaller.

Uninstalling is not the same as deleting a folder. Windows keeps an entry for every
installed program under the Uninstall registry key, with the vendor's UninstallString.
That is what Settings > Apps runs. This module reads those entries and launches the
registered uninstaller (with UAC through ShellExecuteEx) instead of deleting files by hand.
"""
from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from typing import Any

from ..logging_setup import get_logger

log = get_logger("apps")

try:
    import winreg
except ImportError:  # pragma: no cover - non-Windows development
    winreg = None  # type: ignore[assignment]

UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"

SKIP_RELEASE_TYPES = {"update", "hotfix", "security update", "service pack"}


@dataclass
class InstalledApp:
    app_id: str
    hive: str
    subkey: str
    name: str
    version: str = ""
    publisher: str = ""
    location: str = ""
    uninstall: str = ""
    quiet_uninstall: str = ""
    windows_installer: bool = False

    def brief(self) -> dict[str, str]:
        return {
            "app_id": self.app_id,
            "name": self.name,
            "version": self.version,
            "publisher": self.publisher,
            "location": self.location,
        }

    def plan(self) -> dict[str, Any]:
        return {
            "app_id": self.app_id,
            "name": self.name,
            "version": self.version,
            "publisher": self.publisher,
            "location": self.location,
            "command": self.uninstall or self.quiet_uninstall,
            "quiet_command": self.quiet_uninstall,
        }


def _hive_table() -> list[tuple[str, Any, int]]:
    if winreg is None:
        return []
    return [
        ("HKLM64", winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
        ("HKLM32", winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY),
        ("HKCU", winreg.HKEY_CURRENT_USER, 0),
    ]


def _read_values(key) -> dict[str, Any]:
    values: dict[str, Any] = {}
    try:
        count = winreg.QueryInfoKey(key)[1]
    except OSError:
        return values
    for i in range(count):
        try:
            name, value, _kind = winreg.EnumValue(key, i)
        except OSError:
            break
        values[name] = value
    return values


def list_installed() -> list[InstalledApp]:
    if winreg is None:
        return []
    out: list[InstalledApp] = []
    seen: set[str] = set()
    for label, hive, flag in _hive_table():
        try:
            root = winreg.OpenKey(hive, UNINSTALL_KEY, 0, winreg.KEY_READ | flag)
        except OSError:
            continue
        with root:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                app_id = f"{label}\\{sub}"
                if app_id in seen:
                    continue
                try:
                    key = winreg.OpenKey(root, sub, 0, winreg.KEY_READ | flag)
                except OSError:
                    continue
                with key:
                    values = _read_values(key)
                if values.get("SystemComponent") == 1:
                    continue
                if values.get("ParentKeyName"):
                    continue
                release = str(values.get("ReleaseType") or "").strip().lower()
                if release in SKIP_RELEASE_TYPES:
                    continue
                name = str(values.get("DisplayName") or "").strip()
                if not name:
                    continue
                seen.add(app_id)
                out.append(
                    InstalledApp(
                        app_id=app_id,
                        hive=label,
                        subkey=sub,
                        name=name,
                        version=str(values.get("DisplayVersion") or "").strip(),
                        publisher=str(values.get("Publisher") or "").strip(),
                        location=str(values.get("InstallLocation") or "").strip(),
                        uninstall=str(values.get("UninstallString") or "").strip(),
                        quiet_uninstall=str(values.get("QuietUninstallString") or "").strip(),
                        windows_installer=bool(values.get("WindowsInstaller") == 1),
                    )
                )
    return out


def get_app(app_id: str) -> InstalledApp | None:
    if winreg is None or not app_id:
        return None
    label, sep, sub = app_id.partition("\\")
    if not sep:
        return None
    for name, hive, flag in _hive_table():
        if name != label:
            continue
        try:
            key = winreg.OpenKey(hive, f"{UNINSTALL_KEY}\\{sub}", 0, winreg.KEY_READ | flag)
        except OSError:
            return None
        with key:
            values = _read_values(key)
        display = str(values.get("DisplayName") or "").strip()
        if not display:
            return None
        return InstalledApp(
            app_id=app_id,
            hive=label,
            subkey=sub,
            name=display,
            version=str(values.get("DisplayVersion") or "").strip(),
            publisher=str(values.get("Publisher") or "").strip(),
            location=str(values.get("InstallLocation") or "").strip(),
            uninstall=str(values.get("UninstallString") or "").strip(),
            quiet_uninstall=str(values.get("QuietUninstallString") or "").strip(),
            windows_installer=bool(values.get("WindowsInstaller") == 1),
        )
    return None


def _score(app: InstalledApp, query: str) -> int | None:
    name = app.name.lower().strip()
    q = query.lower().strip()
    if not q:
        return None
    if name == q:
        return 0
    if name.startswith(q):
        return 1
    if q in name:
        return 2
    tokens = [t for t in re.split(r"\s+", q) if t]
    if tokens and all(t in name for t in tokens):
        return 3
    if app.publisher and q in app.publisher.lower():
        return 5
    return None


def find_apps(query: str, limit: int = 12) -> list[InstalledApp]:
    query = query.strip()
    if not query:
        return []
    scored: list[tuple[int, int, str, InstalledApp]] = []
    seen: set[tuple[str, str, str]] = set()
    for app in list_installed():
        score = _score(app, query)
        if score is None:
            continue
        sig = (app.name.lower(), app.version.lower(), (app.uninstall or app.location).lower())
        if sig in seen:
            continue
        seen.add(sig)
        scored.append((score, len(app.name), app.name.lower(), app))
    scored.sort(key=lambda t: (t[0], t[1], t[2]))
    return [t[3] for t in scored[:limit]]


# --------------------------------------------------------------------- launch
class _SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("fMask", ctypes.c_ulong),
        ("hwnd", ctypes.c_void_p),
        ("lpVerb", ctypes.c_wchar_p),
        ("lpFile", ctypes.c_wchar_p),
        ("lpParameters", ctypes.c_wchar_p),
        ("lpDirectory", ctypes.c_wchar_p),
        ("nShow", ctypes.c_int),
        ("hInstApp", ctypes.c_void_p),
        ("lpIDList", ctypes.c_void_p),
        ("lpClass", ctypes.c_wchar_p),
        ("hkeyClass", ctypes.c_void_p),
        ("dwHotKey", ctypes.c_ulong),
        ("hIcon", ctypes.c_void_p),
        ("hProcess", ctypes.c_void_p),
    ]


_SEE_MASK_NOCLOSEPROCESS = 0x00000040
_SW_SHOWNORMAL = 1
_WAIT_TIMEOUT = 0x00000102


def split_command(command: str) -> tuple[str, str]:
    """Split a registry UninstallString into (executable, arguments)."""
    cmd = os.path.expandvars(command.strip())
    if not cmd:
        return "", ""
    if cmd.startswith('"'):
        end = cmd.find('"', 1)
        if end > 0:
            return cmd[1:end], cmd[end + 1 :].strip()
    if os.path.isfile(cmd):
        return cmd, ""  # unquoted path with spaces and no arguments
    # Prefer a prefix that ends in a real executable extension (handles "C:\Program Files\App\unins000.exe" /S).
    for match in re.finditer(r"\.(?:exe|com|bat|cmd)\b", cmd, re.IGNORECASE):
        candidate = cmd[: match.end()].strip().strip('"')
        if os.path.isfile(candidate) or shutil.which(candidate):
            return candidate, cmd[match.end() :].strip()
    parts = re.split(r"\s+", cmd, maxsplit=1)
    exe = parts[0].strip('"')
    args = parts[1].strip() if len(parts) > 1 else ""
    if not os.path.isfile(exe):
        resolved = shutil.which(exe)
        if resolved:
            exe = resolved
        elif exe.lower().startswith("msiexec"):
            exe = shutil.which("msiexec.exe") or r"C:\Windows\System32\msiexec.exe"
    return exe, args


def _launch_shell_execute(exe: str, args: str, workdir: str | None) -> tuple[bool, Any, str]:
    """Launch through ShellExecuteEx so manifests/UAC work. Returns (ok, hProcess, error)."""
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    sei = _SHELLEXECUTEINFOW()
    sei.cbSize = ctypes.sizeof(_SHELLEXECUTEINFOW)
    sei.fMask = _SEE_MASK_NOCLOSEPROCESS
    sei.lpVerb = "open"
    sei.lpFile = exe
    sei.lpParameters = args or None
    sei.lpDirectory = workdir or None
    sei.nShow = _SW_SHOWNORMAL
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_SHELLEXECUTEINFOW)]
    shell32.ShellExecuteExW.restype = ctypes.c_int
    ok = shell32.ShellExecuteExW(ctypes.byref(sei))
    if not ok:
        err = ctypes.get_last_error()
        return False, None, f"ShellExecuteEx failed with Windows error {err}"
    return True, sei.hProcess, ""


def _wait_handle(handle, timeout_s: float) -> int | None:
    """Wait for an HPROCESS. Returns the exit code, or None on timeout."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    kernel32.WaitForSingleObject.restype = ctypes.c_ulong
    kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    kernel32.GetExitCodeProcess.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    wait = kernel32.WaitForSingleObject(handle, int(timeout_s * 1000))
    if wait == _WAIT_TIMEOUT:
        return None
    code = ctypes.c_ulong(0)
    kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
    kernel32.CloseHandle(handle)
    return int(code.value)


def run_uninstall(app: InstalledApp, timeout: float = 600.0) -> dict:
    """Run the vendor's registered uninstaller (never deletes folders itself)."""
    command = (app.uninstall or app.quiet_uninstall).strip()
    if not command:
        return {
            "ok": False,
            "error": (
                f"{app.name} has no registered uninstall command. Open "
                "Settings > Apps > Installed apps and remove it there. Nothing was deleted."
            ),
            "app": app.brief(),
            "location": app.location,
        }

    exe, args = split_command(command)
    started = time.monotonic()
    workdir = app.location if app.location and os.path.isdir(app.location) else None

    ok, handle, err = _launch_shell_execute(exe, args, workdir)
    if not ok:
        # Fallback for paths ShellExecute cannot resolve directly.
        log.debug("ShellExecuteEx failed (%s); trying cmd /c", err)
        try:
            proc = subprocess.Popen(command, shell=True, cwd=workdir)
        except OSError as exc:
            return {
                "ok": False,
                "error": f"Could not start the uninstaller: {exc}",
                "command": command,
                "app": app.brief(),
            }
        try:
            exit_code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "pending": True,
                "error": (
                    f"The uninstaller is still open after {int(timeout // 60)} minutes. "
                    "Finish or cancel it in its window."
                ),
                "command": command,
                "app": app.brief(),
            }
    else:
        exit_code = _wait_handle(handle, timeout)
        if exit_code is None:
            return {
                "ok": False,
                "pending": True,
                "error": (
                    f"The uninstaller is still open after {int(timeout // 60)} minutes. "
                    "Finish or cancel it in its window, then check Installed apps."
                ),
                "command": command,
                "app": app.brief(),
            }

    # The registry entry can disappear a moment after the uninstaller exits.
    deadline = time.monotonic() + 20.0
    gone = False
    while time.monotonic() < deadline:
        if get_app(app.app_id) is None:
            gone = True
            break
        time.sleep(0.5)

    result: dict[str, Any] = {
        "app": app.brief(),
        "command": command,
        "exit_code": exit_code,
        "seconds": round(time.monotonic() - started, 1),
    }
    if gone:
        leftover = bool(app.location and os.path.isdir(app.location))
        result.update(
            {
                "ok": True,
                "uninstalled": app.name,
                "note": (
                    f"Uninstalled through its own uninstaller. Leftover folder still exists: "
                    f"{app.location} — the app may keep settings or saves there."
                    if leftover
                    else "The program's uninstaller finished and its Installed apps entry is gone."
                ),
            }
        )
        return result
    result.update(
        {
            "ok": False,
            "error": (
                f"The uninstaller exited (code {exit_code}) but {app.name} is still listed in "
                "Installed apps. It was probably cancelled or needs another step in its window."
            ),
        }
    )
    return result
