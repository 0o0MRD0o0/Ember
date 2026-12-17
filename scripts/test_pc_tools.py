"""PC-control tools test: run_command, write_file, read_file, download_file.

Runs entirely on local temp folders and a localhost HTTP server (no external
network). Exercises a real mini app build: write source, run it, read it back.
"""
from __future__ import annotations

import functools
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.tools import registry  # noqa: E402
from app.tools.registry import ToolContext  # noqa: E402

CTX = ToolContext(actions_enabled=True)


def call(name: str, **args) -> dict:
    return registry.execute(name, json.dumps(args), CTX)


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002
        pass


def start_server(directory: Path):
    handler = functools.partial(QuietHandler, directory=str(directory))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def main() -> int:
    for name in ("run_command", "write_file", "read_file", "download_file"):
        assert name in registry.TOOL_NAMES, f"missing tool schema: {name}"
    print("schemas:", ", ".join(sorted(registry.TOOL_NAMES)))

    tmp = Path(tempfile.mkdtemp(prefix="ember_pc_tools_"))
    try:
        # ---- write_file / read_file ---------------------------------------
        src = tmp / "Projects" / "demo" / "src" / "hello.py"
        res = call(
            "write_file",
            path=str(src),
            content='print("Hello from Ember-built app!")\n',
        )
        assert res.get("ok") and res.get("created"), res
        assert src.is_file() and "Ember-built" in src.read_text(encoding="utf-8")
        print("write_file create:", registry._short(res))

        res = call("write_file", path=str(src), content="# second line\n", append=True)
        assert res.get("ok") and res.get("appended"), res
        assert src.read_text(encoding="utf-8").count("Ember-built") == 1
        print("write_file append:", registry._short(res))

        res = call("read_file", path=str(src))
        assert res.get("ok") and "Ember-built" in res["content"], res
        assert not res.get("truncated")
        print("read_file:", registry._short(res))

        big = tmp / "long.txt"
        big.write_text("x" * 500, encoding="utf-8")
        res = call("read_file", path=str(big), max_chars=200)
        assert res.get("ok") and len(res["content"]) == 200 and res.get("truncated"), res

        binary = tmp / "blob.bin"
        binary.write_bytes(b"\x00\x01\x02\x03\x00binary")
        res = call("read_file", path=str(binary))
        assert not res.get("ok") and "binary" in res["error"].lower(), res

        assert not call("read_file", path=str(tmp / "missing.txt")).get("ok")
        assert not call("read_file", path=str(tmp)).get("ok")
        print("read_file guards: ok")

        # ---- run_command: build and run the mini app -----------------------
        py = sys.executable.replace("'", "''")
        project = tmp / "Projects" / "demo"
        res = call(
            "run_command",
            command=f"& '{py}' 'src\\hello.py'",
            cwd=str(project),
            timeout=60,
        )
        assert res.get("ok"), res
        assert res.get("exit_code") == 0
        assert "Hello from Ember-built app!" in res.get("stdout", ""), res
        print("run_command build/run:", registry._short(res), "| stdout:", res["stdout"].strip())

        res = call("run_command", command="Write-Output 'quoted \"text\" and ✓'")
        assert res.get("ok") and 'quoted "text" and ✓' in res.get("stdout", ""), res
        print("run_command quoting/unicode: ok")

        res = call("run_command", command="exit 7")
        assert not res.get("ok") and res.get("exit_code") == 7, res
        print("run_command nonzero:", res.get("error"))

        assert not call("run_command", command="").get("ok")
        assert not call("run_command", command="Write-Output hi", cwd=str(tmp / "nope")).get("ok")

        t0 = time.monotonic()
        res = call("run_command", command="Start-Sleep -Seconds 20", timeout=5)
        elapsed = time.monotonic() - t0
        assert not res.get("ok") and "timed out" in res.get("error", ""), res
        assert elapsed < 12, f"timeout took too long ({elapsed:.1f}s)"
        print(f"run_command timeout: killed in {elapsed:.1f}s")

        # ---- download_file via localhost server ----------------------------
        serve = tmp / "serve"
        serve.mkdir()
        payload = bytes(range(256)) * 1024  # 256 KB binary payload
        (serve / "payload.bin").write_bytes(payload)
        server, base = start_server(serve)
        try:
            dl = tmp / "dl"
            res = call("download_file", url=f"{base}/payload.bin", destination=str(dl) + os.sep)
            assert res.get("ok"), res
            first = Path(res["path"])
            assert first == dl / "payload.bin" and first.read_bytes() == payload, res
            print("download_file:", registry._short(res))

            res2 = call("download_file", url=f"{base}/payload.bin", destination=str(dl) + os.sep)
            assert res2.get("ok"), res2
            second = Path(res2["path"])
            assert second == dl / "payload (1).bin" and second.exists(), res2

            res3 = call(
                "download_file",
                url=f"{base}/payload.bin",
                destination=str(first),
                overwrite=True,
            )
            assert res3.get("ok") and Path(res3["path"]) == first, res3
            assert first.read_bytes() == payload

            custom = dl / "custom.dat"
            res4 = call("download_file", url=f"{base}/payload.bin", destination=str(custom))
            assert res4.get("ok") and custom.read_bytes() == payload, res4

            assert not list(dl.glob("*.part")), "temporary .part file left behind"

            res404 = call("download_file", url=f"{base}/missing.bin", destination=str(dl) + os.sep)
            assert not res404.get("ok") and "Download failed" in res404.get("error", ""), res404
            assert not call("download_file", url="ftp://example.com/x").get("ok")
            print("download_file overwrite/404/guards: ok")
        finally:
            server.shutdown()
            server.server_close()

        # ---- master actions gate -------------------------------------------
        blocked = ToolContext(actions_enabled=False)
        for name, args in (
            ("run_command", {"command": "Write-Output nope"}),
            ("write_file", {"path": str(tmp / "nope.txt"), "content": "x"}),
            ("read_file", {"path": str(src)}),
            ("download_file", {"url": "https://example.com/x"}),
        ):
            res = registry.execute(name, json.dumps(args), blocked)
            assert not res.get("ok") and "switched off" in res.get("error", ""), (name, res)
        assert not (tmp / "nope.txt").exists()
        print("actions_enabled gate: ok")

        print("\nPC TOOLS OK")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
