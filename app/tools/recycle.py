"""Recycle Bin delete through the Win32 shell API. No third-party dependency."""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from pathlib import Path

FO_DELETE = 0x0003
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOERRORUI = 0x0400


class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("wFunc", wintypes.UINT),
        ("pFrom", wintypes.LPCWSTR),
        ("pTo", wintypes.LPCWSTR),
        ("fFlags", ctypes.c_uint16),
        ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", wintypes.LPCWSTR),
    ]


def move_to_recycle_bin(paths: list[Path]) -> tuple[bool, str]:
    """Send files/folders to the Recycle Bin. Returns (ok, message)."""
    if not paths:
        return False, "No paths given."
    # The API wants a double-NUL terminated list of absolute paths.
    joined = "\0".join(str(p.resolve()) for p in paths) + "\0\0"
    op = SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = FO_DELETE
    op.pFrom = joined
    op.pTo = None
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
    op.fAnyOperationsAborted = False
    op.hNameMappings = None
    op.lpszProgressTitle = None

    try:
        result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    except Exception as exc:  # noqa: BLE001
        return False, f"Shell delete failed: {exc}"

    if result != 0:
        return False, f"Shell delete returned code {result} (0x{result:X})."
    if op.fAnyOperationsAborted:
        return False, "The operation was aborted by the shell."
    return True, "Moved to Recycle Bin."


def is_on_recycle_capable_volume(path: Path) -> bool:
    try:
        drive = os.path.splitdrive(str(path.resolve()))[0]
        return bool(drive)
    except Exception:  # noqa: BLE001
        return False
