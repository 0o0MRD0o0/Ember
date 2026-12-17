"""Settings dialog end-to-end test (headless).

Proves every field is editable, the raw JSON editor can change/add arbitrary keys,
invalid JSON blocks Save, and saved values are written to config.json AND applied
live to the running window (switches, TTS, Whisper, model picker, engine unload).

The operator's original config is restored at the end, on disk too.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

from app.config import CONFIG  # noqa: E402
from app.paths import CONFIG_PATH  # noqa: E402
from app.tts.engine import EDGE_DEFAULT_VOICE  # noqa: E402
from app.ui import theme  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.settings_dialog import SettingsDialog  # noqa: E402


def main() -> int:
    orig = CONFIG.as_dict()
    app = QApplication(sys.argv)
    app.setStyleSheet(theme.STYLESHEET)
    window = MainWindow()

    unloaded: list[int] = []
    orig_unload = window.engine.unload

    def counting_unload() -> None:
        unloaded.append(1)
        orig_unload()

    window.engine.unload = counting_unload  # type: ignore[method-assign]

    try:
        dialog = SettingsDialog(window)
        assert dialog.values is None

        # ---- Voice tab
        dialog.stt_model.setCurrentText("tiny.en")
        dialog.stt_language.setText("fr")
        dialog.tts_rate.setValue(220)
        dialog.tts_volume.setValue(35)
        voice = dialog.tts_voice.itemData(1) if dialog.tts_voice.count() > 1 else ""
        if dialog.tts_voice.count() > 1:
            dialog.tts_voice.setCurrentIndex(1)

        # TTS engine: SAPI disables the neural-only fields, edge disables the SAPI voice picker.
        assert dialog.tts_engine.currentData() == "edge", "default TTS engine should be edge"
        assert dialog.tts_edge_voice.isEnabled() and dialog.tts_pitch.isEnabled()
        assert not dialog.tts_voice.isEnabled()
        dialog.tts_engine.setCurrentIndex(dialog.tts_engine.findData("sapi"))
        assert not dialog.tts_edge_voice.isEnabled() and not dialog.tts_pitch.isEnabled()
        assert dialog.tts_voice.isEnabled()
        dialog.tts_engine.setCurrentIndex(dialog.tts_engine.findData("edge"))
        assert dialog.tts_edge_voice.isEnabled() and dialog.tts_pitch.isEnabled()
        assert not dialog.tts_voice.isEnabled()
        edge_idx = dialog.tts_edge_voice.findData("en-GB-SoniaNeural")
        assert edge_idx >= 0, "en-GB-SoniaNeural missing from neural voice list"
        dialog.tts_edge_voice.setCurrentIndex(edge_idx)
        dialog.tts_pitch.setValue(15)
        print("TTS engine controls toggle correctly; chose en-GB-SoniaNeural, pitch +15 Hz")

        dialog.mic_combo.setCurrentIndex(dialog.mic_combo.findData(-1))

        # ---- Model tab
        dialog.temperature.setValue(0.35)
        dialog.top_p.setValue(0.75)
        dialog.max_tokens.setValue(512)
        dialog.context.setValue(8192)
        dialog.gpu_layers.setValue(99)
        dialog.system_prompt.setPlainText("You are a test prompt.")
        backend_idx = dialog.backend.findData("llamacpp")
        assert backend_idx >= 0
        dialog.backend.setCurrentIndex(backend_idx)
        model_id = dialog.model_combo.currentData()
        assert model_id, "no model available in the picker"

        # ---- Actions & Safety tab
        dialog.confirm_deletes.setChecked(False)
        dialog.web_results.setValue(8)
        dialog.weather_units.setCurrentIndex(dialog.weather_units.findData("imperial"))

        # ---- Advanced tab: JSON reflects the form values just set
        dialog.tabs.setCurrentWidget(dialog.tab_advanced)
        app.processEvents()
        raw = json.loads(dialog.json_edit.toPlainText())
        assert raw["temperature"] == 0.35, raw["temperature"]
        assert raw["confirm_deletes"] is False
        assert raw["weather_units"] == "imperial"
        assert raw["tts_rate"] == 220
        assert raw["tts_engine"] == "edge", raw["tts_engine"]
        assert raw["tts_edge_voice"] == "en-GB-SoniaNeural", raw["tts_edge_voice"]
        assert raw["tts_pitch"] == 15, raw["tts_pitch"]

        # Edit any key: add a custom key, change a non-form key, and change a form key
        # via JSON only (its widget was not touched, so the JSON edit must win).
        raw["custom_flag"] = {"hello": "world"}
        raw["theme"] = "light"
        raw["web_results"] = 6
        dialog.json_edit.setPlainText(json.dumps(raw, indent=2))
        assert dialog._json_dirty

        # ---- invalid JSON must block Save without closing the dialog
        dialog.json_edit.setPlainText("{ this is not json")
        dialog._on_save()
        assert dialog.values is None, "invalid JSON was accepted"
        assert dialog.result() != QDialog.DialogCode.Accepted
        assert dialog.tabs.currentWidget() is dialog.tab_advanced
        assert dialog.json_status.text().startswith("Invalid JSON")
        print("invalid JSON blocked:", dialog.json_status.text())

        # ---- restore valid edited JSON and save
        dialog.json_edit.setPlainText(json.dumps(raw, indent=2))
        dialog._on_save()
        assert dialog.values is not None, "valid JSON was rejected"
        assert dialog.result() == QDialog.DialogCode.Accepted
        values = dialog.values
        assert values["custom_flag"] == {"hello": "world"}
        assert values["theme"] == "light"
        assert values["web_results"] == 6, "JSON edit to untouched form key was overwritten"
        assert values["temperature"] == 0.35
        assert values["tts_rate"] == 220
        assert values["tts_engine"] == "edge"
        assert values["tts_edge_voice"] == "en-GB-SoniaNeural"
        assert values["tts_pitch"] == 15
        assert values["stt_model"] == "tiny.en"
        assert values["confirm_deletes"] is False
        print("dialog values:", {k: values[k] for k in (
            "stt_model", "stt_language", "tts_rate", "tts_volume", "tts_engine",
            "tts_edge_voice", "tts_pitch", "temperature", "top_p", "max_tokens",
            "context", "confirm_deletes", "web_results", "weather_units", "theme",
            "custom_flag",
        )})

        # ---- apply live
        window.apply_settings(values)

        assert CONFIG.get("temperature") == 0.35
        assert CONFIG.get("top_p") == 0.75
        assert CONFIG.get("max_tokens") == 512
        assert CONFIG.get("context") == 8192
        assert CONFIG.get("system_prompt") == "You are a test prompt."
        assert CONFIG.get("backend") == "llamacpp"
        assert CONFIG.get("model_id") == model_id
        assert CONFIG.get("confirm_deletes") is False
        assert CONFIG.get("web_results") == 6
        assert CONFIG.get("weather_units") == "imperial"
        assert CONFIG.get("theme") == "light"
        assert CONFIG.get("custom_flag") == {"hello": "world"}
        assert CONFIG.get("mic_device") == -1
        assert CONFIG.get("tts_engine") == "edge"
        assert CONFIG.get("tts_edge_voice") == "en-GB-SoniaNeural"
        assert CONFIG.get("tts_pitch") == 15

        on_disk = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        assert on_disk["custom_flag"] == {"hello": "world"}, "custom key not persisted"
        assert on_disk["temperature"] == 0.35
        assert on_disk["confirm_deletes"] is False
        print("config.json persisted with custom key and all edited fields")

        # live runtime
        assert window.tts.rate == 220 and abs(window.tts.volume - 0.35) < 1e-6
        assert window.tts.voice_hint == voice
        assert window.tts.engine == "edge"
        assert window.tts.edge_voice == "en-GB-SoniaNeural"
        assert window.tts.pitch == 15
        assert window.whisper.model_size == "tiny.en"
        assert window.whisper.language == "fr"
        assert window.sw_stt.isChecked() is True
        assert window.sw_tts.isChecked() is True
        assert window.sw_actions.isChecked() is True
        assert window.mic_combo.currentData() == -1
        assert window.model_combo.currentData() == model_id
        assert window.model_note.text().strip() != ""
        assert unloaded, "engine.unload() was not called after context/model plan change"
        assert window.status_label.text().startswith("Settings saved — applied live")
        print("live apply: switches, TTS, Whisper, mic picker, model picker, engine unload, status -> ok")

        # top_p is actually plumbed into both backends
        import inspect

        from app.llm.llama_server import LlamaServer
        from app.llm.ollama_backend import OllamaBackend

        assert "top_p" in inspect.signature(LlamaServer.chat_stream).parameters
        assert "top_p" in inspect.signature(OllamaBackend.chat_stream).parameters
        print("top_p plumbed into llama.cpp and Ollama chat_stream signatures")

        # ---- reopening the dialog shows what was saved
        dialog2 = SettingsDialog(window)
        assert dialog2.temperature.value() == 0.35
        assert dialog2.confirm_deletes.isChecked() is False
        assert dialog2.stt_model.currentText() == "tiny.en"
        assert dialog2.stt_language.text() == "fr"
        assert dialog2.tts_rate.value() == 220
        assert dialog2.tts_volume.value() == 35
        assert dialog2.tts_engine.currentData() == "edge"
        assert dialog2.tts_edge_voice.currentData() == "en-GB-SoniaNeural"
        assert dialog2.tts_pitch.value() == 15
        assert dialog2.tts_edge_voice.isEnabled() and not dialog2.tts_voice.isEnabled()
        assert dialog2.web_results.value() == 6
        assert dialog2.weather_units.currentData() == "imperial"
        dialog2.tabs.setCurrentWidget(dialog2.tab_advanced)
        app.processEvents()
        reopened = json.loads(dialog2.json_edit.toPlainText())
        assert reopened["custom_flag"] == {"hello": "world"}
        assert reopened["theme"] == "light"
        print("reopened dialog reflects saved values and custom key")

        # ---- restore defaults fills every field with DEFAULTS (nothing saved yet)
        dialog2._restore_defaults()
        assert dialog2.temperature.value() == 0.7
        assert dialog2.confirm_deletes.isChecked() is True
        assert dialog2.stt_model.currentText() == "base.en"
        assert dialog2.web_results.value() == 5
        assert dialog2.tts_rate.value() == 180
        assert dialog2.tts_engine.currentData() == "edge"
        assert dialog2.tts_edge_voice.currentData() == EDGE_DEFAULT_VOICE
        assert dialog2.tts_pitch.value() == 0
        assert dialog2.weather_units.currentData() == "metric"
        dialog2.reject()
        print("restore defaults: ok")

        # ---- image attach auto-switches a text-only model to a downloaded vision model
        vision_id = window._vision_model_id()
        if vision_id:
            text_idx = -1
            for i in range(window.model_combo.count()):
                mid = window.model_combo.itemData(i)
                if mid and not window.engine.describe(mid).get("vision"):
                    text_idx = i
                    break
            assert text_idx >= 0, "no text-only model in the picker"
            window.model_combo.setCurrentIndex(text_idx)
            text_model = window.model_combo.currentData()
            assert not window.engine.describe(text_model).get("vision")
            img_dir = Path(tempfile.mkdtemp(prefix="ember_vision_test_"))
            img_path = img_dir / "probe.png"
            Image.new("RGB", (64, 48), (200, 60, 60)).save(img_path)
            try:
                window._attach_image(str(img_path))
                assert window.pending_image == str(img_path)
                assert not window.image_chip.isHidden()
                assert window.model_combo.currentData() == vision_id, (
                    f"expected auto-switch to {vision_id}, got {window.model_combo.currentData()}"
                )
                activity_plain = window.activity.toPlainText()
                assert "switched model to" in activity_plain, (
                    "auto-switch was not logged in Activity"
                )
                assert "will read it" in window.status_label.text()
                print(f"vision auto-switch on attach: {text_model} -> {vision_id} (logged in Activity)")
            finally:
                window._clear_image()
                img_path.unlink(missing_ok=True)
                img_dir.rmdir()
        else:
            print("vision auto-switch: SKIPPED — no downloaded vision model")

        # ---- DeleteConfirmDialog still resolves its Accept enum (PySide6 6.12 has no
        # instance-level dialog.Accepted; this was crashing the old Settings/deletion paths)
        from PySide6.QtCore import QTimer

        from app.tools.files import build_delete_request
        from app.ui.dialogs import DeleteConfirmDialog

        tmpdir = Path(tempfile.mkdtemp(prefix="ember_settings_test_"))
        victim = tmpdir / "victim.txt"
        victim.write_text("x")
        try:
            req = build_delete_request([str(victim)])
            confirm_dialog = DeleteConfirmDialog(req, window)
            QTimer.singleShot(20, confirm_dialog.accept)
            result = confirm_dialog.exec()
            assert result == QDialog.DialogCode.Accepted
            print("DeleteConfirmDialog Accepted enum: ok")
        finally:
            victim.unlink(missing_ok=True)
            tmpdir.rmdir()

        print("\nSETTINGS OK")
        return 0
    finally:
        try:
            window.engine.unload = orig_unload  # type: ignore[method-assign]
        except Exception:  # noqa: BLE001
            pass
        window.close()
        app.processEvents()
        with CONFIG._lock:
            CONFIG._data.clear()
            CONFIG._data.update(orig)
        CONFIG.save()
        assert CONFIG.as_dict() == orig, "original config was not restored"
        print("original config restored")


if __name__ == "__main__":
    raise SystemExit(main())
