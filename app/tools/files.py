"""File listing, search and guarded deletion."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..logging_setup import get_logger
from ..paths import human_size
from . import safety
from .recycle import move_to_recycle_bin

log = get_logger("files")

MAX_SCAN_ENTRIES = 5000
MAX_SCAN_SECONDS = 6.0
MAX_READ_CHARS = 12000


@dataclass
class DeleteEntry:
    path: Path
    kind: str
    size: int

    def as_dict(self) -> dict:
        return {"path": str(self.path), "kind": self.kind, "size": self.size}


@dataclass
class DeleteRequest:
    entries: list[DeleteEntry] = field(default_factory=list)

    @property
    def total_bytes(self) -> int:
        return sum(e.size for e in self.entries)

    @property
    def paths(self) -> list[Path]:
        return [e.path for e in self.entries]

    def summary(self) -> str:
        return f"{len(self.entries)} item(s), {human_size(self.total_bytes)}"


def _dir_size(path: Path, deadline: float) -> int:
    total = 0
    try:
        for root, _dirs, files in os.walk(path):
            if time.monotonic() > deadline:
                break
            for name in files:
                try:
                    total += (Path(root) / name).stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


def _describe(path: Path) -> DeleteEntry:
    deadline = time.monotonic() + MAX_SCAN_SECONDS
    if path.is_dir():
        return DeleteEntry(path, "folder", _dir_size(path, deadline))
    try:
        return DeleteEntry(path, "file", path.stat().st_size)
    except OSError:
        return DeleteEntry(path, "file", 0)


def list_directory(raw_path: str, limit: int = 120) -> dict:
    p = safety.resolve(raw_path)
    if not p.exists():
        return {"ok": False, "error": f"Not found: {p}"}
    if not p.is_dir():
        return {"ok": False, "error": f"Not a folder: {p}"}

    items = []
    try:
        with os.scandir(p) as it:
            entries = sorted(it, key=lambda e: (not e.is_dir(), e.name.lower()))
            for e in entries[:limit]:
                try:
                    size = e.stat().st_size
                except OSError:
                    size = 0
                items.append(
                    {
                        "name": e.name,
                        "type": "folder" if e.is_dir() else "file",
                        "size": human_size(size) if e.is_file() else "",
                    }
                )
            total = len(entries)
    except PermissionError:
        return {"ok": False, "error": f"Access denied: {p}"}

    return {
        "ok": True,
        "path": str(p),
        "count": total,
        "shown": len(items),
        "items": items,
    }


def find_files(raw_root: str, pattern: str, limit: int = 100) -> dict:
    root = safety.resolve(raw_root)
    if not root.is_dir():
        return {"ok": False, "error": f"Not a folder: {root}"}
    pattern = (pattern or "*").strip()
    if any(ch in pattern for ch in "\\/"):
        return {"ok": False, "error": "Pattern must be a file name pattern, not a path."}

    matches: list[dict] = []
    deadline = time.monotonic() + MAX_SCAN_SECONDS
    scanned = 0
    try:
        for path in root.rglob(pattern):
            scanned += 1
            if time.monotonic() > deadline or len(matches) >= limit or scanned > MAX_SCAN_ENTRIES:
                break
            try:
                st = path.stat()
            except OSError:
                continue
            matches.append(
                {
                    "path": str(path),
                    "type": "folder" if path.is_dir() else "file",
                    "size": human_size(st.st_size),
                    "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)),
                }
            )
    except PermissionError:
        return {"ok": False, "error": f"Access denied under {root}"}

    return {
        "ok": True,
        "root": str(root),
        "pattern": pattern,
        "count": len(matches),
        "truncated": len(matches) >= limit or time.monotonic() > deadline,
        "matches": matches,
    }


def write_file(raw_path: str, content: str = "", append: bool = False) -> dict:
    """Create/overwrite/append a UTF-8 text file, creating parent folders as needed."""
    p = safety.resolve(raw_path)
    if p.exists() and p.is_dir():
        return {"ok": False, "error": f"Path is a folder, not a file: {p}"}
    data = (content or "").encode("utf-8")
    existed = p.exists()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "ab" if append else "wb") as fh:
            fh.write(data)
    except OSError as exc:
        return {"ok": False, "error": f"Could not write {p}: {exc}"}
    return {
        "ok": True,
        "path": str(p),
        "bytes": len(data),
        "created": (not existed) and not append,
        "appended": bool(append),
        "size": human_size(p.stat().st_size) if p.exists() else human_size(len(data)),
    }


def read_file(raw_path: str, max_chars: int = 4000) -> dict:
    """Read a text file, capped at max_chars. Rejects binary files."""
    p = safety.resolve(raw_path)
    if not p.exists():
        return {"ok": False, "error": f"Not found: {p}"}
    if p.is_dir():
        return {"ok": False, "error": f"Not a file: {p}. Use list_directory for folders."}
    try:
        limit = int(max_chars)
    except (TypeError, ValueError):
        limit = 4000
    limit = max(200, min(MAX_READ_CHARS, limit))
    try:
        size = p.stat().st_size
        with open(p, "rb") as fh:
            # Up to 4 bytes per char for UTF-8 plus a BOM; enough for `limit` chars.
            raw = fh.read(limit * 4 + 16)
    except OSError as exc:
        return {"ok": False, "error": f"Could not read {p}: {exc}"}

    if raw.startswith(b"\xff\xfe"):
        text = raw[2:].decode("utf-16-le", errors="replace")
    elif raw.startswith(b"\xfe\xff"):
        text = raw[2:].decode("utf-16-be", errors="replace")
    else:
        if b"\x00" in raw[:2048]:
            return {
                "ok": False,
                "error": f"{p} looks like a binary file ({human_size(size)}); not shown as text.",
            }
        text = raw.decode("utf-8", errors="replace")

    consumed_all = size <= len(raw)
    truncated = (not consumed_all) or len(text) > limit
    return {
        "ok": True,
        "path": str(p),
        "bytes": size,
        "size": human_size(size),
        "content": text[:limit],
        "truncated": truncated,
    }


def build_delete_request(raw_paths: list[str]) -> DeleteRequest:
    """Validate and describe. Raises safety.UnsafePath on anything questionable."""
    if not raw_paths:
        raise safety.UnsafePath("No paths were supplied for deletion.")

    resolved: list[Path] = []
    for raw in raw_paths:
        p = safety.resolve(raw)
        safety.assert_deletable(p)
        if p not in resolved:
            resolved.append(p)

    # Drop children of other targets so nothing is double-counted.
    top_level = [
        p for p in resolved
        if not any(other != p and other in p.parents for other in resolved)
    ]
    return DeleteRequest(entries=[_describe(p) for p in top_level])


def delete_paths(request: DeleteRequest, permanent: bool) -> dict:
    """Execute an already-confirmed delete."""
    if not request.entries:
        return {"ok": False, "error": "Nothing to delete."}

    if permanent:
        failures = []
        for entry in request.entries:
            try:
                if entry.path.is_dir():
                    _rmtree(entry.path)
                else:
                    entry.path.unlink()
            except Exception as exc:  # noqa: BLE001
                failures.append(f"{entry.path}: {exc}")
        if failures:
            return {"ok": False, "error": "; ".join(failures)}
        return {
            "ok": True,
            "mode": "permanent",
            "deleted": [str(p) for p in request.paths],
            "freed": human_size(request.total_bytes),
        }

    ok, message = move_to_recycle_bin(request.paths)
    return {
        "ok": ok,
        "mode": "recycle_bin",
        "deleted": [str(p) for p in request.paths] if ok else [],
        "message": message,
    }


def _rmtree(path: Path) -> None:
    import shutil

    def onerror(func, target, _exc):
        try:
            os.chmod(target, 0o700)
            func(target)
        except Exception:  # noqa: BLE001
            pass

    shutil.rmtree(path, onerror=onerror)
