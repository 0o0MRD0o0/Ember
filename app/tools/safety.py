"""Path validation. Destructive actions pass through here before anything moves."""
from __future__ import annotations

import os
from pathlib import Path

from ..paths import ROOT

_WINDOWS = os.environ.get("SystemRoot", r"C:\Windows")
_PROGRAM_FILES = os.environ.get("ProgramFiles", r"C:\Program Files")
_PROGRAM_FILES_X86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
_PROGRAM_DATA = os.environ.get("ProgramData", r"C:\ProgramData")
_USERPROFILE = os.environ.get("USERPROFILE", r"C:\Users")

PROTECTED_ROOTS: tuple[Path, ...] = tuple(
    Path(p) for p in (
        _WINDOWS,
        _PROGRAM_FILES,
        _PROGRAM_FILES_X86,
        _PROGRAM_DATA,
        _USERPROFILE,
        Path(_USERPROFILE) / "AppData",
        Path(_USERPROFILE) / "Documents",
        Path(_USERPROFILE) / "Desktop",
        Path(_USERPROFILE) / "Downloads",
        ROOT,
    ) if p
)

# Deleting inside these is fine; deleting the root itself is not.
PROTECTED_EXACT = {p.resolve() for p in PROTECTED_ROOTS} | {
    Path("C:/"), Path("C:/Windows"), Path("C:/Users"),
}


class UnsafePath(ValueError):
    pass


def resolve(raw: str) -> Path:
    if not raw or not str(raw).strip():
        raise UnsafePath("Empty path.")
    text = os.path.expandvars(os.path.expanduser(str(raw).strip().strip('"')))
    if any(ch in text for ch in "*?<>|"):
        raise UnsafePath(f"Wildcards are not allowed in destructive paths: {raw}")
    p = Path(text)
    if not p.is_absolute():
        p = (Path.home() / p)
    try:
        p = p.resolve(strict=False)
    except OSError as exc:
        raise UnsafePath(f"Could not resolve {raw}: {exc}") from exc
    return p


def assert_deletable(path: Path) -> None:
    """Raise UnsafePath unless this exact path may be removed."""
    resolved = path.resolve(strict=False)
    if resolved in PROTECTED_EXACT:
        raise UnsafePath(f"Refusing to delete a protected root: {resolved}")
    if resolved.parent == resolved:
        raise UnsafePath(f"Refusing to delete a drive root: {resolved}")
    parts = {p.lower() for p in resolved.parts}
    if "windows" in parts and "system32" in parts:
        raise UnsafePath(f"Refusing to delete inside System32: {resolved}")
    if resolved == ROOT or ROOT in resolved.parents:
        raise UnsafePath("Refusing to delete Ember's own program files.")
    if not resolved.exists():
        raise UnsafePath(f"Path does not exist: {resolved}")
    if resolved.is_symlink():
        raise UnsafePath(f"Refusing to delete a symlink target: {resolved}")
