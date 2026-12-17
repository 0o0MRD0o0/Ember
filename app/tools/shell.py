"""PowerShell command execution for the tool layer.

Commands run non-interactively with a windowless process, capture stdout/stderr
separately, and are terminated (including child processes) when they time out.
"""
from __future__ import annotations

import base64
import os
import shutil
import subprocess
from pathlib import Path

from ..logging_setup import get_logger
from . import safety

log = get_logger("shell")

CREATE_NO_WINDOW = 0x08000000
DEFAULT_TIMEOUT = 120
MAX_TIMEOUT = 600
MAX_STDOUT_CHARS = 3000
MAX_STDERR_CHARS = 1500


def _powershell() -> str:
    """Windows PowerShell 5.1 ships with Windows; fall back to pwsh/PATH if missing."""
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    candidate = Path(system_root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if candidate.is_file():
        return str(candidate)
    return shutil.which("powershell") or shutil.which("pwsh") or "powershell.exe"


def _decode_output(data: bytes) -> str:
    """PowerShell 5.1 writes UTF-16LE with BOM even when stdout is redirected."""
    if not data:
        return ""
    if data.startswith(b"\xff\xfe"):
        return data[2:].decode("utf-16-le", errors="replace")
    if data.startswith(b"\xfe\xff"):
        return data[2:].decode("utf-16-be", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("mbcs", errors="replace")


def _clip(text: str, limit: int) -> tuple[str, bool]:
    text = text.replace("\r\n", "\n").strip("\n")
    if len(text) <= limit:
        return text, False
    return text[:limit] + "\n...(truncated)", True


def run_command(command: str, cwd: str = "", timeout: int | float | str = DEFAULT_TIMEOUT) -> dict:
    cmd = (command or "").strip()
    if not cmd:
        return {"ok": False, "error": "No command given."}

    workdir = safety.resolve(cwd) if (cwd or "").strip() else Path.home()
    if not workdir.exists():
        return {"ok": False, "error": f"Working folder not found: {workdir}"}
    if not workdir.is_dir():
        return {"ok": False, "error": f"Not a folder: {workdir}"}

    try:
        seconds = int(float(timeout))
    except (TypeError, ValueError):
        seconds = DEFAULT_TIMEOUT
    seconds = max(5, min(MAX_TIMEOUT, seconds))

    # -EncodedCommand takes UTF-16LE base64, so quotes/newlines/Unicode in the
    # command survive untouched. The prefix forces UTF-8 piped output and hides
    # PowerShell's progress CLIXML stream.
    script = (
        "$ProgressPreference = 'SilentlyContinue'; "
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "$OutputEncoding = [System.Text.Encoding]::UTF8; " + cmd
    )
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    args = [
        _powershell(),
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-EncodedCommand",
        encoded,
    ]
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"

    try:
        proc = subprocess.Popen(
            args,
            cwd=str(workdir),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            creationflags=CREATE_NO_WINDOW,
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"Could not start PowerShell: {exc}"}

    timed_out = False
    try:
        out_bytes, err_bytes = proc.communicate(timeout=seconds)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=10,
                creationflags=CREATE_NO_WINDOW,
            )
        except Exception:  # noqa: BLE001
            pass
        try:
            out_bytes, err_bytes = proc.communicate(timeout=5)
        except Exception:  # noqa: BLE001
            proc.kill()
            out_bytes, err_bytes = proc.communicate()

    stdout, stdout_cut = _clip(_decode_output(out_bytes), MAX_STDOUT_CHARS)
    stderr, stderr_cut = _clip(_decode_output(err_bytes), MAX_STDERR_CHARS)
    code = proc.returncode
    ok = (code == 0) and not timed_out
    result: dict = {
        "ok": ok,
        "exit_code": code,
        "cwd": str(workdir),
        "stdout": stdout,
        "stderr": stderr,
    }
    if stdout_cut or stderr_cut:
        result["truncated"] = True
    if timed_out:
        result["error"] = f"Command timed out after {seconds}s and was killed."
    elif code != 0:
        first_line = next((ln.strip() for ln in (stderr or stdout).splitlines() if ln.strip()), "")
        detail = f": {first_line[:200]}" if first_line else ""
        result["error"] = f"Command exited with code {code}{detail}"
    log.info("run_command exit=%s cwd=%s cmd=%r", code, workdir, cmd[:160])
    return result
