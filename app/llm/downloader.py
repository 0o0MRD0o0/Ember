"""Resumable HTTP downloads for GGUF files, with progress and cancel support."""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Callable

import requests

from ..logging_setup import get_logger

log = get_logger("download")

ProgressCb = Callable[[int, int], None]  # bytes_done, bytes_total (total may be 0)


class DownloadCancelled(Exception):
    pass


def download_file(
    url: str,
    dest: Path,
    progress: ProgressCb | None = None,
    cancel: threading.Event | None = None,
    chunk: int = 1 << 20,
    retries: int = 4,
) -> Path:
    """Download to `dest` with HTTP range resume. Safe to call again after a failure."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")

    for attempt in range(1, retries + 1):
        have = part.stat().st_size if part.exists() else 0
        headers = {"User-Agent": "Ember/1.0"}
        if have:
            headers["Range"] = f"bytes={have}-"

        try:
            with requests.get(url, headers=headers, stream=True, timeout=(15, 60)) as r:
                if r.status_code == 416:  # already complete
                    part.replace(dest)
                    return dest
                if r.status_code not in (200, 206):
                    raise RuntimeError(f"HTTP {r.status_code} for {url}")

                total = 0
                if r.status_code == 206:
                    cr = r.headers.get("Content-Range", "")
                    if "/" in cr:
                        try:
                            total = int(cr.rsplit("/", 1)[1])
                        except ValueError:
                            total = 0
                else:
                    total = int(r.headers.get("Content-Length") or 0)
                    have = 0
                    if part.exists():
                        part.unlink()

                mode = "ab" if have else "wb"
                done = have
                last_emit = 0.0
                with open(part, mode) as fh:
                    for block in r.iter_content(chunk_size=chunk):
                        if cancel is not None and cancel.is_set():
                            raise DownloadCancelled()
                        if not block:
                            continue
                        fh.write(block)
                        done += len(block)
                        now = time.monotonic()
                        if progress and (now - last_emit > 0.15):
                            progress(done, total)
                            last_emit = now
                if progress:
                    progress(done, total or done)
                part.replace(dest)
                return dest
        except DownloadCancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - retry loop is the point
            log.warning("download attempt %s/%s failed: %s", attempt, retries, exc)
            if attempt == retries:
                raise
            time.sleep(min(2 * attempt, 8))

    raise RuntimeError("unreachable")


def free_space_gb(path: Path) -> float:
    try:
        usage = os.statvfs(path)  # type: ignore[attr-defined]
        return usage.f_bavail * usage.f_frsize / (1024 ** 3)
    except Exception:
        import shutil

        return shutil.disk_usage(path).free / (1024 ** 3)
