"""Installed-program uninstall verification.

1. Lists installed programs through the registry.
2. Finds a real program by fuzzy name (no uninstall).
3. Creates a fake installed app in HKCU\\...\\Uninstall whose registered uninstaller
   removes its own registry entry; runs it through the uninstall_app tool with the
   confirmation callback and asserts the entry is gone and the result is ok.
4. Asserts uninstall is blocked without a confirmation channel.
5. Asserts ambiguous names return candidates and do not run anything.
"""
from __future__ import annotations

import json
import sys
import winreg
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.tools import apps, registry  # noqa: E402
from app.tools.registry import ToolContext  # noqa: E402

TEST_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\EmberUninstallProbe"
TEST_KEY_FULL = f"HKCU\\{TEST_KEY}"


def seed_fake_app() -> None:
    key = winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER,
        TEST_KEY,
        0,
        winreg.KEY_WRITE | winreg.KEY_WOW64_64KEY,
    )
    with key:
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, "Ember Uninstall Probe App")
        winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, "1.2.3")
        winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, "Ember Test Publisher")
        winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, str(Path.home()))
        # The "uninstaller" removes its own registry entry, like a real one.
        command = f'cmd.exe /c reg delete "{TEST_KEY_FULL}" /f'
        winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, command)


def cleanup_fake_app() -> None:
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, TEST_KEY)
    except OSError:
        pass


def main() -> int:
    print("== installed programs")
    installed = apps.list_installed()
    print(f"found {len(installed)} installed programs")
    assert len(installed) > 5, "registry scan found suspiciously few programs"
    for sample in installed[:5]:
        print("  -", sample.name, "|", sample.version, "|", sample.publisher[:40])

    print("\n== fuzzy search (no uninstall)")
    queries = ["steam", installed[0].name.split()[0], installed[1].name]
    for query in queries:
        matches = apps.find_apps(query)
        print(f"  {query!r}: {len(matches)} match(es)", "->", [m.name for m in matches[:3]])
        assert matches, f"expected at least one match for {query}"
    exact = apps.find_apps("Steam")
    if exact:
        print("  Steam entry:", exact[0].brief())

    print("\n== split_command")
    cases = [
        ('"C:\\Program Files\\App\\unins000.exe" /SILENT', "C:\\Program Files\\App\\unins000.exe", "/SILENT"),
        ("MsiExec.exe /X{1234-5678}", None, "/X{1234-5678}"),
    ]
    for raw, want_exe, want_args in cases:
        exe, args = apps.split_command(raw)
        print(f"  {raw!r} -> exe={exe!r} args={args!r}")
        assert args == want_args
        if want_exe:
            assert exe == want_exe

    print("\n== end-to-end uninstall through the tool")
    cleanup_fake_app()
    seed_fake_app()
    try:
        found = apps.find_apps("Ember Uninstall Probe")
        assert found and found[0].name == "Ember Uninstall Probe App", "fake app not found"

        # no confirmation channel -> blocked, entry must still exist
        ctx_blocked = ToolContext(actions_enabled=True, confirm_uninstall=None)
        res = registry.execute("uninstall_app", json.dumps({"app": "Ember Uninstall Probe"}), ctx_blocked)
        print("  blocked:", registry._short(res))
        assert not res.get("ok") and apps.get_app(found[0].app_id) is not None

        # cancel -> entry must stay
        ctx_cancel = ToolContext(actions_enabled=True, confirm_uninstall=lambda plan: False)
        res = registry.execute("uninstall_app", json.dumps({"app": "Ember Uninstall Probe"}), ctx_cancel)
        print("  cancelled:", registry._short(res))
        assert not res.get("ok") and res.get("cancelled")
        assert apps.get_app(found[0].app_id) is not None

        # approve -> the registered uninstaller runs and removes the entry
        seen_plans: list[dict] = []

        def approve(plan: dict) -> bool:
            seen_plans.append(plan)
            print("  confirm dialog would show:", plan["name"], "|", plan["command"])
            return True

        ctx_ok = ToolContext(actions_enabled=True, confirm_uninstall=approve)
        res = registry.execute("uninstall_app", json.dumps({"app": "Ember Uninstall Probe"}), ctx_ok)
        print("  result:", json.dumps(res, default=str)[:400])
        assert seen_plans, "confirmation was never requested"
        assert res.get("ok"), f"uninstall failed: {res}"
        assert res.get("uninstalled") == "Ember Uninstall Probe App"
        assert apps.get_app(found[0].app_id) is None, "registry entry still present after uninstall"
        assert not res.get("deleted"), "uninstall must use the uninstaller, not delete files"
        print("  registry entry removed by the registered uninstaller: ok")
    finally:
        cleanup_fake_app()

    print("\n== ambiguous match returns candidates without running anything")
    # Two fake entries with a shared word.
    names = ["Ember Choice App One", "Ember Choice App Two"]
    dict_keys = [
        r"Software\Microsoft\Windows\CurrentVersion\Uninstall\EmberChoiceOne",
        r"Software\Microsoft\Windows\CurrentVersion\Uninstall\EmberChoiceTwo",
    ]
    try:
        for name, sub in zip(names, dict_keys):
            key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, sub, 0, winreg.KEY_WRITE)
            with key:
                winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, name)
                winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, "cmd.exe /c exit 0")
        called = {"n": 0}

        def confirm(plan: dict) -> bool:
            called["n"] += 1
            return True

        ctx = ToolContext(actions_enabled=True, confirm_uninstall=confirm)
        res = registry.execute("uninstall_app", json.dumps({"app": "Ember Choice App"}), ctx)
        print("  needs_choice:", res.get("needs_choice"), "| candidates:", [c["name"] for c in res.get("candidates", [])])
        assert res.get("needs_choice") and len(res.get("candidates", [])) == 2
        assert called["n"] == 0, "confirmation must not run when the match is ambiguous"
    finally:
        for sub in dict_keys:
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
            except OSError:
                pass

    print("\nAPP UNINSTALL OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
