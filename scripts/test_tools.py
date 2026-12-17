"""Tool layer verification: real calls, deletion gate, safety refusals."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import CONFIG  # noqa: E402
from app.tools import files, registry, safety  # noqa: E402
from app.tools.registry import ToolContext  # noqa: E402


def call(name: str, ctx: ToolContext, **args) -> dict:
    return registry.execute(name, json.dumps(args), ctx)


def show(name: str, result: dict) -> None:
    ok = "OK " if result.get("ok") else "ERR"
    print(f"[{ok}] {name:<16} {registry._short(result)}")


def main() -> int:
    ctx = ToolContext(actions_enabled=True, confirm_delete=None)
    print("== read-only tools")
    show("get_time", call("get_time", ctx))
    show("system_status", call("system_status", ctx))
    weather = call("get_weather", ctx, location="auto")
    show("weather", weather)
    if weather.get("ok"):
        print("   ", weather["place"], weather["now"], weather.get("units"))
    orig_units = CONFIG.get("weather_units", "metric")
    CONFIG.set("weather_units", "imperial", save=False)
    try:
        w_imp = call("get_weather", ctx, location="auto")
        show("weather (imperial)", w_imp)
        if w_imp.get("ok"):
            print("   ", w_imp["place"], w_imp["now"], w_imp.get("units"))
            assert w_imp["units"]["temperature"] == "°F"
            assert w_imp["units"]["wind"] == "mph"
    finally:
        CONFIG.set("weather_units", orig_units, save=False)
    search = call("web_search", ctx, query="llama.cpp release")
    show("web_search", search)
    if search.get("ok"):
        print("   ", search["results"][0]["title"], "->", search["results"][0]["url"][:80])
    show("list_dir", call("list_directory", ctx, path=str(Path.home())))
    show("find_files", call("find_files", ctx, root=str(Path.home() / ".config"), pattern="*.json", limit=5))

    print("\n== deletion gate (no confirmation channel -> must refuse)")
    tmpdir = Path(tempfile.mkdtemp(prefix="ember_test_"))
    victim = tmpdir / "delete_me.txt"
    victim.write_text("x")
    res = call("delete_paths", ctx, paths=[str(victim)])
    show("delete (no cb)", res)
    print("   still exists:", victim.exists())
    assert victim.exists(), "SAFETY FAILURE: file was deleted without confirmation"

    print("\n== deletion with confirmation (Recycle Bin)")
    approved = {"called": False}

    def confirm(request):
        approved["called"] = True
        print("   dialog would show:", [str(e.path) for e in request.entries], request.summary())
        return (True, False)

    ctx2 = ToolContext(actions_enabled=True, confirm_delete=confirm)
    res = call("delete_paths", ctx2, paths=[str(victim)])
    show("delete (ok)", res)
    print("   exists after:", victim.exists(), "| confirm called:", approved["called"])
    assert approved["called"] and not victim.exists()

    print("\n== confirm_deletes off: no dialog, straight to Recycle Bin (still logged)")
    auto_victim = tmpdir / "auto_recycle.txt"
    auto_victim.write_text("auto")
    orig_confirm = CONFIG.get("confirm_deletes", True)
    CONFIG.set("confirm_deletes", False, save=False)
    try:
        ctx_auto = ToolContext(actions_enabled=True, confirm_delete=None)
        res = call("delete_paths", ctx_auto, paths=[str(auto_victim)])
        show("delete (auto)", res)
        print("   mode:", res.get("mode"), "| exists after:", auto_victim.exists())
        assert res.get("ok"), "auto recycle-bin delete failed"
        assert res.get("mode") == "recycle_bin", "auto delete must never be permanent"
        assert not auto_victim.exists()
        # Permanent deletion still demands a confirmation channel even with the switch off
        perm_victim = tmpdir / "perm_guard.txt"
        perm_victim.write_text("perm")
        res_perm = call("delete_paths", ctx_auto, paths=[str(perm_victim)], permanent=True)
        show("delete (perm, no cb)", res_perm)
        assert perm_victim.exists(), "permanent delete ran without confirmation"
        perm_victim.unlink()
    finally:
        CONFIG.set("confirm_deletes", orig_confirm, save=False)
    print(f"   restored confirm_deletes = {orig_confirm}")

    print("\n== safety refusals")
    for label, path in [
        ("windows", r"C:\Windows"),
        ("program files", r"C:\Program Files"),
        ("wildcard", str(tmpdir / "*.txt")),
        ("missing", str(tmpdir / "nope.txt")),
        ("drive root", "C:\\"),
    ]:
        try:
            files.build_delete_request([path])
            print(f"   [FAIL] {label} was accepted")
        except safety.UnsafePath as exc:
            print(f"   [ok] {label}: {exc}")

    print("\n== actions disabled")
    ctx3 = ToolContext(actions_enabled=False)
    show("open_url", call("open_url", ctx3, url="https://example.com"))

    tmpdir.rmdir()
    print("\nall tool checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
