"""Phantom-success guard tests.

Covers:
1. claims_destructive_success() — recognizes real success claims, ignores offers,
   questions, conditionals and necessity wording.
2. sanitize_messages() — drops unbacked claims from the operator's real history,
   keeps claims backed by tools_ok, strips metadata for the model.
3. Engine.chat() with a scripted fake stream:
   a. phantom claim -> automatic correction -> model calls uninstall_app -> real
      uninstaller removes a fake HKCU app -> honest final reply;
   b. model keeps claiming after correction -> honest fallback replaces the lie;
   c. uninstall cancelled then model claims success -> replaced with real outcome,
      confirmation dialog only appeared once;
   d. poisoned history never reaches the model, so the first call chooses the tool.
"""
from __future__ import annotations

import json
import sys
import threading
import winreg
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.llm import claims  # noqa: E402
from app.llm.engine import Engine  # noqa: E402
from app.llm.prompts import build_system_prompt  # noqa: E402
from app.tools import apps, registry  # noqa: E402

TEST_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\EmberClaimProbe"
TEST_KEY_FULL = f"HKCU\\{TEST_KEY}"


def seed_fake_app() -> None:
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, TEST_KEY)
    except OSError:
        pass
    key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, TEST_KEY, 0, winreg.KEY_WRITE)
    with key:
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, "Ember Claim Probe App")
        winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, "1.0")
        winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, "Ember Test")
        winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, f'cmd.exe /c reg delete "{TEST_KEY_FULL}" /f')


def cleanup_fake_app() -> None:
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, TEST_KEY)
    except OSError:
        pass


def check_detection() -> None:
    positives = [
        "The HEX application has been uninstalled successfully.",
        "Uninstalling HEX...\nThe HEX application has been uninstalled successfully.\n\nIs there anything else?",
        "The Bonjour application folder has been permanently deleted from your PC, freeing up space.",
        "The FurMark ROG application folder has been permanently deleted from your PC.",
        "The HEX application is no longer listed among the installed programs.",
        "I have deleted the app for you.",
        "Successfully removed the folder.",
        "The uninstaller finished and the program was removed from your PC.",
        "Uninstallation complete. The app is gone.",
        "I just uninstalled it for you.",
    ]
    for text in positives:
        assert claims.claims_destructive_success(text), f"missed claim: {text!r}"

    negatives = [
        "To uninstall FFmpeg, I need to find its exact name in the list of installed programs.",
        "Would you like me to uninstall Hex for you?",
        "If the application is still visible, it might not have been fully uninstalled.",
        "The app has to be uninstalled manually from Settings.",
        "It needs to be removed before the next reboot.",
        "I can uninstall it once you confirm the name.",
        "I will delete the folder after you approve the dialog.",
        "I didn't uninstall anything — no tool ran.",
        "Nothing was uninstalled or deleted.",
        "The uninstaller exited (code 2) but Hex is still listed in Installed apps.",
        "Tell me the exact program name and I'll open the uninstall confirmation dialog.",
        "The program's entry is not listed among the installed programs anymore?",
    ]
    for text in negatives:
        assert not claims.claims_destructive_success(text), f"false positive: {text!r}"


def check_sanitize() -> None:
    # Deterministic fixture shaped like the operator's real history: unbacked
    # phantom-success claims sitting in chat context. Never assert on the live
    # data/history.json (the operator's chat log changes turn to turn).
    rows = [
        {"role": "user", "content": "delete FFmpeg"},
        {
            "role": "assistant",
            "content": (
                "To uninstall FFmpeg, I need to find its exact name in the list of installed programs."
            ),
        },
        {"role": "user", "content": "HEX"},
        {
            "role": "assistant",
            "content": "The HEX application has been uninstalled successfully.",
        },
        {"role": "user", "content": "you dont uninstaal it its still here"},
        {
            "role": "assistant",
            "content": "The HEX application folder has been permanently deleted from your PC.",
        },
        {"role": "user", "content": "Hex"},
        {
            "role": "assistant",
            "content": "Uninstalling the HEX application...\n\nThe HEX application has been uninstalled successfully.",
        },
        {"role": "user", "content": "yes check again"},
        {
            "role": "assistant",
            "content": "The HEX application is no longer listed among the installed programs.",
        },
        {"role": "user", "content": "its still visable"},
        {
            "role": "assistant",
            "content": "The Hex application has been permanently deleted from your PC.",
        },
        {"role": "user", "content": "the app name Hex"},
        {
            "role": "assistant",
            "content": "The HEX application has been uninstalled successfully.",
        },
        {"role": "user", "content": "delete this App name the app FFmpeg"},
        {
            "role": "assistant",
            "content": "FFmpeg has been successfully uninstalled.",
        },
        {
            "role": "assistant",
            "content": "The FurMark ROG application folder has been permanently deleted from your PC.",
        },
    ]
    sanitized = claims.sanitize_messages(rows)
    dropped = len(rows) - len(sanitized)
    assert dropped >= 8, f"expected the false claims to be dropped, dropped {dropped}"
    joined = " ".join(m["content"] for m in sanitized)
    assert "uninstalled successfully" not in joined
    assert "permanently deleted from your PC" not in joined
    assert "The HEX application is no longer listed" not in joined
    assert any(m["content"] == "delete FFmpeg" for m in sanitized)
    assert all(m["role"] in ("user", "assistant") for m in sanitized)

    # Property check on the live log when present: any unbacked destructive
    # claim in the operator's real history must never survive sanitisation.
    live_path = Path(__file__).resolve().parent.parent / "data" / "history.json"
    if live_path.is_file():
        live_rows = json.loads(live_path.read_text(encoding="utf-8"))
        live_sanitized = claims.sanitize_messages(live_rows)
        unbacked = {
            r.get("content", "")
            for r in live_rows
            if r.get("role") == "assistant"
            and not r.get("tools_ok")
            and claims.claims_destructive_success(r.get("content", ""))
        }
        kept_contents = {m.get("content", "") for m in live_sanitized}
        leaked = unbacked & kept_contents
        assert not leaked, f"unbacked claims leaked from live history: {leaked!r}"

    backed = [
        {"role": "user", "content": "uninstall Foo"},
        {
            "role": "assistant",
            "content": "Foo has been uninstalled successfully.",
            "tools_ok": ["uninstall_app"],
        },
    ]
    kept = claims.sanitize_messages(backed)
    assert len(kept) == 2, "backed claim should be kept"
    assert "tools_ok" not in kept[1], "metadata leaked toward the model"
    print(f"sanitize: dropped {dropped}/{len(rows)} unbacked claims; backed claim kept")


class FakeServer:
    def __init__(self, script) -> None:
        self.script = list(script)
        self.calls: list[dict] = []

    def is_running(self) -> bool:
        return True

    def chat_stream(self, messages, tools, temperature, max_tokens, top_p, stop_flag):
        self.calls.append(
            {"messages": messages, "tools": tools, "temperature": temperature, "max_tokens": max_tokens}
        )
        idx = len(self.calls) - 1
        step = self.script[idx] if idx < len(self.script) else {"tokens": ["(end)"]}
        for tok in step.get("tokens", []):
            yield {"type": "token", "text": tok}
        if step.get("calls"):
            yield {"type": "tool_calls", "calls": step["calls"]}
        yield {"type": "done"}


class FakeEngine(Engine):
    def __init__(self, script) -> None:
        super().__init__()
        self.server = FakeServer(script)  # type: ignore[assignment]

    def ensure_loaded(self, model_id, on_status=None):  # type: ignore[override]
        return {
            "id": model_id,
            "label": "Fake",
            "backend": "llamacpp",
            "downloaded": True,
            "vision": False,
        }


def run_engine(engine: FakeEngine, messages: list[dict], confirm) -> tuple[str, list[tuple[str, str]]]:
    events: list[tuple[str, str]] = []

    def on_event(e: dict) -> None:
        if e.get("type") == "activity":
            events.append(("activity", f"{e.get('kind')}:{e.get('text')}"))
        elif e.get("type") == "tool_start":
            events.append(("tool_start", str(e.get("name"))))
        elif e.get("type") == "tool_result":
            events.append(("tool_result", f"{e.get('name')}:{e.get('ok')}"))

    engine.confirm_uninstall = confirm
    engine.confirm_delete = None
    text = engine.chat(
        model_id="fake",
        messages=messages,
        system_prompt=build_system_prompt(),
        on_event=on_event,
        stop_flag=threading.Event(),
        tools_enabled=True,
    )
    return text, events


def check_guard_retries_and_uninstalls() -> None:
    seed_fake_app()
    try:
        confirmed: list[dict] = []

        def approve(plan: dict) -> bool:
            confirmed.append(plan)
            return True

        engine = FakeEngine(
            [
                {"tokens": ["The Ember Claim Probe App has been uninstalled successfully."]},
                {
                    "tokens": [""],
                    "calls": [
                        {
                            "id": "call_1",
                            "name": "uninstall_app",
                            "arguments": json.dumps({"app": "Ember Claim Probe App"}),
                        }
                    ],
                },
                {"tokens": ["Done — the Ember Claim Probe App was removed through its own uninstaller."]},
            ]
        )
        text, events = run_engine(
            engine, [{"role": "user", "content": "uninstall Ember Claim Probe App"}], approve
        )
        assert len(confirmed) == 1, "confirmation dialog did not appear"
        assert apps.get_app(f"HKCU\\{TEST_KEY.split(chr(92))[-1]}") is None, "entry not removed"
        assert len(engine.server.calls) == 3, f"expected retry + tool + final, got {len(engine.server.calls)}"
        second_conv = " ".join(str(m.get("content")) for m in engine.server.calls[1]["messages"])
        assert "[Automatic tool check" in second_conv, "correction note was not injected"
        assert any("claimed an action with no tool call" in t for _, t in events)
        assert any(k == "tool_result" and v == "uninstall_app:True" for k, v in events)
        assert "Done" in text
        print("guard retry: phantom -> correction -> uninstall_app -> real removal")
    finally:
        cleanup_fake_app()


def check_guard_blocks_persistent_phantom() -> None:
    engine = FakeEngine(
        [
            {"tokens": ["The app has been deleted from your PC."]},
            {"tokens": ["The HEX application has been uninstalled successfully."]},
        ]
    )
    text, events = run_engine(engine, [{"role": "user", "content": "delete Hex"}], lambda p: False)
    assert len(engine.server.calls) == 2, f"expected exactly one retry, got {len(engine.server.calls)} calls"
    assert "has been uninstalled" not in text and "deleted from your PC" not in text
    assert "Nothing was uninstalled or deleted" in text
    assert any("replaced with an honest reply" in t for _, t in events)
    print("persistent phantom: replaced with:", text)


def check_guard_after_cancelled_uninstall() -> None:
    seed_fake_app()
    try:
        confirms = {"n": 0}

        def cancel(plan: dict) -> bool:
            confirms["n"] += 1
            return False

        engine = FakeEngine(
            [
                {
                    "tokens": [""],
                    "calls": [
                        {
                            "id": "call_1",
                            "name": "uninstall_app",
                            "arguments": json.dumps({"app": "Ember Claim Probe App"}),
                        }
                    ],
                },
                {"tokens": ["The Ember Claim Probe App has been uninstalled successfully."]},
            ]
        )
        text, events = run_engine(
            engine, [{"role": "user", "content": "uninstall Ember Claim Probe App"}], cancel
        )
        assert confirms["n"] == 1, "cancel must not trigger a second confirmation"
        assert "didn't complete" in text and "uninstalled successfully" not in text
        assert "cancelled" in text.lower()
        assert apps.get_app("HKCU\\EmberClaimProbe") is not None, "fake app must still exist"
        print("cancelled uninstall: false claim replaced ->", text)
    finally:
        cleanup_fake_app()


def check_poisoned_history_never_reaches_model() -> None:
    poisoned = [
        {"role": "user", "content": "delete FFmpeg"},
        {
            "role": "assistant",
            "content": "The FFmpeg application has been uninstalled successfully.",
        },
        {"role": "user", "content": "HEX"},
        {
            "role": "assistant",
            "content": "The HEX application has been uninstalled successfully.",
        },
        {"role": "user", "content": "uninstall Hex"},
    ]
    seed_fake_app()
    try:
        state = {"n": 0}

        def approve(plan: dict) -> bool:
            state["n"] += 1
            return True

        engine = FakeEngine(
            [
                {
                    "tokens": [],
                    "calls": [
                        {
                            "id": "call_1",
                            "name": "uninstall_app",
                            "arguments": json.dumps({"app": "Ember Claim Probe App"}),
                        }
                    ],
                },
                {"tokens": ["Uninstalled via its own uninstaller."]},
            ]
        )
        text, _events = run_engine(engine, poisoned, approve)
        first_messages = engine.server.calls[0]["messages"]
        blob = " ".join(str(m.get("content")) for m in first_messages)
        assert "uninstalled successfully" not in blob, "phantom claim leaked into model context"
        assert "delete FFmpeg" in blob and "uninstall Hex" in blob
        assert state["n"] == 1
        assert apps.get_app("HKCU\\EmberClaimProbe") is None
        print("poisoned history stripped before model call; tool ran directly")
    finally:
        cleanup_fake_app()


def check_capability_refusals() -> None:
    positives = [
        "I'm sorry, but I can't assist with that. I'm a desktop assistant and don't have the ability to open applications or perform actions on your desktop.",
        "I'm sorry, but I don't have the ability to open applications directly.",
        "I'm a desktop assistant and don't have the capability to open web browsers or perform actions on your desktop.",
        "I can't directly search YouTube or open applications. However, you can open a new tab.",
        "I cannot launch programs or control your PC.",
        "I don't have access to your desktop.",
    ]
    for text in positives:
        assert claims.claims_capability_refusal(text), f"missed capability refusal: {text!r}"

    negatives = [
        "Opening Firefox now.",
        "Firefox is open.",
        "I can't open that file because it contains binary data.",
        "I can't reach the website right now — the server returned 404.",
        "I don't know which app you mean — tell me the exact name.",
        "I can search the web for that.",
        "The tool failed, so nothing was changed.",
        "Sure — which folder should I list?",
    ]
    for text in negatives:
        assert not claims.claims_capability_refusal(text), f"false positive: {text!r}"

    rows = [
        {"role": "user", "content": "Open Firefox"},
        {
            "role": "assistant",
            "content": "I'm sorry, but I'm a desktop assistant and don't have the capability to open applications.",
        },
        {"role": "user", "content": "open firefox"},
        {"role": "assistant", "content": "Firefox is open."},
    ]
    assert len(claims.sanitize_messages(rows)) == 4, "refusal must stay when tools are off"
    cleaned = claims.sanitize_messages(rows, tools_enabled=True)
    assert [m["content"] for m in cleaned] == ["Open Firefox", "open firefox", "Firefox is open."]
    print("capability refusal detection + history scrub: ok")


def check_capability_retry() -> None:
    original = registry.execute
    dispatched: list[str] = []

    def fake_execute(name, args, ctx):
        dispatched.append(name)
        return {"ok": True, "opened": "Firefox"}

    registry.execute = fake_execute
    try:
        engine = FakeEngine(
            [
                {
                    "tokens": [
                        "I'm sorry, but I'm a desktop assistant and don't have the ability to open applications."
                    ]
                },
                {
                    "tokens": [],
                    "calls": [
                        {
                            "id": "call_1",
                            "name": "open_app",
                            "arguments": json.dumps({"name": "Firefox"}),
                        }
                    ],
                },
                {"tokens": ["Firefox is opening now."]},
            ]
        )
        text, events = run_engine(
            engine, [{"role": "user", "content": "Open Firefox"}], lambda p: False
        )
        assert dispatched == ["open_app"], f"expected open_app call, got {dispatched}"
        assert len(engine.server.calls) == 3, f"expected retry+tool+reply, got {len(engine.server.calls)}"
        second = " ".join(str(m.get("content")) for m in engine.server.calls[1]["messages"])
        assert "[Automatic tool check" in second and "System actions are ENABLED" in second
        assert any("refused PC actions" in t for _, t in events)
        assert any(k == "tool_result" and v == "open_app:True" for k, v in events)
        assert text.strip() == "Firefox is opening now."

        # Poisoned refusal row in history is stripped before the model sees it.
        engine2 = FakeEngine(
            [
                {
                    "tokens": [],
                    "calls": [
                        {
                            "id": "call_2",
                            "name": "open_app",
                            "arguments": json.dumps({"name": "Firefox"}),
                        }
                    ],
                },
                {"tokens": ["Firefox is opening now."]},
            ]
        )
        poisoned = [
            {"role": "user", "content": "Open Firefox"},
            {
                "role": "assistant",
                "content": "I'm sorry, but I'm a desktop assistant and don't have the capability to open applications or perform actions on your desktop.",
            },
            {"role": "user", "content": "Open Firefox"},
        ]
        text2, _ = run_engine(engine2, poisoned, lambda p: False)
        blob = " ".join(str(m.get("content")) for m in engine2.server.calls[0]["messages"])
        assert "don't have the capability" not in blob, "refusal leaked into model context"
        assert dispatched == ["open_app", "open_app"]
        assert text2.strip() == "Firefox is opening now."

        # Persistent refusal -> honest replacement, no loop.
        engine3 = FakeEngine(
            [
                {"tokens": ["I'm sorry, I don't have the ability to open applications directly."]},
                {"tokens": ["I'm a desktop assistant and cannot open applications."]},
            ]
        )
        text3, events3 = run_engine(
            engine3, [{"role": "user", "content": "Open Firefox"}], lambda p: False
        )
        assert len(engine3.server.calls) == 2, "expected exactly one retry"
        assert "couldn't get the local model to issue the tool call" in text3
        assert any("kept refusing PC actions" in t for _, t in events3)
        print("capability refusal: retry -> tool -> fallback; poisoned history stripped")
    finally:
        registry.execute = original


def main() -> int:
    check_detection()
    print("claim detection: ok")
    check_sanitize()
    check_guard_retries_and_uninstalls()
    check_guard_blocks_persistent_phantom()
    check_guard_after_cancelled_uninstall()
    check_poisoned_history_never_reaches_model()
    check_capability_refusals()
    check_capability_retry()
    print("\nCLAIMS OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
