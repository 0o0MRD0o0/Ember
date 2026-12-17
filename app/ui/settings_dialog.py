"""Full settings editor.

Every value in config.json is reachable from this dialog: form fields for the
common ones, a raw JSON editor for everything else. Nothing in here is locked —
the operator owns the machine.
"""
from __future__ import annotations

import copy
import json

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..config import CONFIG, DEFAULTS
from ..paths import CONFIG_PATH
from ..stt.recorder import Recorder
from ..tts.engine import EDGE_DEFAULT_VOICE, EDGE_VOICES
from . import theme


def _merge_defaults(raw: dict) -> dict:
    base = copy.deepcopy(DEFAULTS)
    for key, value in raw.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            base[key] = _merge_defaults_into(base[key], value)
        else:
            base[key] = value
    return base


def _merge_defaults_into(base: dict, override: dict) -> dict:
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            base[k] = _merge_defaults_into(base[k], v)
        else:
            base[k] = v
    return base


def _scroll(page: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.NoFrame)
    area.setWidget(page)
    return area


def _section(text: str) -> QLabel:
    label = QLabel(text.upper())
    label.setStyleSheet(
        f"color:{theme.MUTED};font-size:8pt;font-weight:600;letter-spacing:1px;margin-top:4px;"
    )
    return label


def _divider() -> QFrame:
    line = QFrame()
    line.setObjectName("Divider")
    line.setFixedHeight(1)
    line.setStyleSheet(f"background:{theme.BORDER};")
    return line


def _field(title: str, widget: QWidget, hint: str = "") -> QWidget:
    holder = QWidget()
    lay = QVBoxLayout(holder)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(3)
    name = QLabel(title)
    name.setStyleSheet("font-size:9pt;")
    lay.addWidget(name)
    lay.addWidget(widget)
    if hint:
        note = QLabel(hint)
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{theme.MUTED};font-size:8pt;")
        lay.addWidget(note)
    return holder


def _as_int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _coerce_config_types(data: dict) -> dict:
    """Normalize built-in scalar keys to their default types; custom keys pass through."""
    for key, default in DEFAULTS.items():
        if key not in data:
            continue
        value = data[key]
        if isinstance(default, bool):
            data[key] = bool(value)
        elif isinstance(default, int):
            try:
                data[key] = int(value)
            except (TypeError, ValueError):
                pass
        elif isinstance(default, float):
            try:
                data[key] = float(value)
            except (TypeError, ValueError):
                pass
    return data


def _combo_set(combo: QComboBox, value, fallback=None) -> None:
    idx = combo.findData(value)
    if idx < 0 and fallback is not None:
        idx = combo.findData(fallback)
    if idx >= 0:
        combo.setCurrentIndex(idx)


class SettingsDialog(QDialog):
    def __init__(self, window) -> None:
        super().__init__(window)
        self.window = window
        self.values: dict | None = None
        self._loading = True
        self._setting_json = False
        self._json_ready = False
        self._json_dirty = False
        self._snapshot: dict = {}

        self.setWindowTitle("Settings")
        self.setMinimumSize(700, 740)
        self.setModal(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(10)

        head = QLabel("Settings")
        head.setStyleSheet("font-size:14pt;font-weight:600;")
        root.addWidget(head)

        sub = QLabel(
            "Everything is editable here. Changes are written to config.json and applied "
            "to the running app the moment you save. System actions stay off until you flip them back on."
        )
        sub.setWordWrap(True)
        sub.setStyleSheet(f"color:{theme.MUTED};")
        root.addWidget(sub)

        self.tabs = QTabWidget()
        self.tab_voice = self._build_voice()
        self.tab_model = self._build_model()
        self.tab_safety = self._build_safety()
        self.tab_advanced = self._build_advanced()
        self.tabs.addTab(self.tab_voice, "Voice")
        self.tabs.addTab(self.tab_model, "Model")
        self.tabs.addTab(self.tab_safety, "Actions & Safety")
        self.tabs.addTab(self.tab_advanced, "Advanced JSON")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        root.addWidget(self.tabs, 1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        btn_reset = QPushButton("Restore defaults")
        btn_reset.setObjectName("Ghost")
        btn_reset.setToolTip("Fill every field with the built-in default. Nothing is saved until you click Save changes.")
        btn_reset.clicked.connect(self._restore_defaults)
        footer.addWidget(btn_reset)
        self.hint = QLabel("")
        self.hint.setStyleSheet(f"color:{theme.MUTED};font-size:8.5pt;")
        footer.addWidget(self.hint, 1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        save = QPushButton("Save changes")
        save.setObjectName("Primary")
        save.setDefault(True)
        save.clicked.connect(self._on_save)
        footer.addWidget(cancel)
        footer.addWidget(save)
        root.addLayout(footer)

        self._load_from(CONFIG.as_dict())
        self._loading = False

    # ------------------------------------------------------------------ tabs
    def _build_voice(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 14, 16, 16)
        lay.setSpacing(12)

        lay.addWidget(_section("Speech to text"))
        self.stt_enabled = QCheckBox("Voice input enabled (arms the microphone button)")
        lay.addWidget(self.stt_enabled)

        self.stt_model = QComboBox()
        self.stt_model.setEditable(True)
        for name in ("tiny.en", "base.en", "small.en", "medium.en", "large-v3", "distil-small.en"):
            self.stt_model.addItem(name)
        lay.addWidget(
            _field(
                "Whisper model",
                self.stt_model,
                "Type any faster-whisper model name. Models are fetched to models\\whisper on first use.",
            )
        )

        self.stt_device = QComboBox()
        self.stt_device.addItem("CPU — keeps all VRAM for the language model", "cpu")
        self.stt_device.addItem("GPU (CUDA) — needs cuDNN, uses VRAM", "cuda")
        lay.addWidget(_field("Transcription device", self.stt_device))

        self.stt_compute = QComboBox()
        for ct in ("int8", "int8_float32", "float16", "float32"):
            self.stt_compute.addItem(ct, ct)
        lay.addWidget(
            _field("Compute type", self.stt_compute, "CPU: int8 (fast, low RAM). CUDA: float16.")
        )

        self.stt_language = QLineEdit()
        self.stt_language.setPlaceholderText("en — leave empty to auto-detect")
        lay.addWidget(
            _field(
                "Spoken language",
                self.stt_language,
                "ISO code like en, de, fr. *.en Whisper models always transcribe English.",
            )
        )

        self.mic_combo = QComboBox()
        self.mic_combo.addItem("System default microphone", -1)
        for dev in Recorder.devices():
            label = dev["name"] + (" (default)" if dev["default"] else "")
            self.mic_combo.addItem(label, dev["index"])
        lay.addWidget(
            _field(
                "Microphone",
                self.mic_combo,
                "The ⟳ button in the sidebar rescans devices while the app is open.",
            )
        )

        lay.addWidget(_divider())
        lay.addWidget(_section("Text to speech"))
        self.tts_enabled = QCheckBox("Voice output enabled (speak replies out loud)")
        lay.addWidget(self.tts_enabled)

        self.tts_engine = QComboBox()
        self.tts_engine.addItem("Microsoft Neural — natural, human (needs internet)", "edge")
        self.tts_engine.addItem("Windows SAPI — offline, robotic", "sapi")
        self.tts_engine.currentIndexChanged.connect(self._update_tts_controls)
        lay.addWidget(
            _field(
                "Voice engine",
                self.tts_engine,
                "Neural is the human-sounding voice. If the network is down Ember falls "
                "back to Windows SAPI automatically.",
            )
        )

        self.tts_rate = QSpinBox()
        self.tts_rate.setRange(80, 320)
        self.tts_rate.setSingleStep(10)
        self.tts_rate.setSuffix(" wpm")
        lay.addWidget(_field("Speaking rate", self.tts_rate, "180 is a normal conversational pace; 200+ is faster."))

        self.tts_volume = QSpinBox()
        self.tts_volume.setRange(0, 100)
        self.tts_volume.setSuffix(" %")
        lay.addWidget(_field("Volume", self.tts_volume))

        self.tts_edge_voice = QComboBox()
        for voice_id, label in EDGE_VOICES:
            self.tts_edge_voice.addItem(label, voice_id)
        lay.addWidget(
            _field(
                "Neural voice",
                self.tts_edge_voice,
                "Microsoft Edge neural voices. Pick a different voice to change how human it sounds.",
            )
        )

        self.tts_pitch = QSpinBox()
        self.tts_pitch.setRange(-50, 50)
        self.tts_pitch.setSingleStep(5)
        self.tts_pitch.setSuffix(" Hz")
        lay.addWidget(
            _field("Neural pitch", self.tts_pitch, "Lower is deeper, higher is brighter. 0 is the voice's natural pitch.")
        )

        self.tts_voice = QComboBox()
        self.tts_voice.addItem("System default voice", "")
        try:
            for voice in self.window.tts.available_voices():
                self.tts_voice.addItem(voice, voice)
        except Exception:  # noqa: BLE001 - voice enumeration must never block the dialog
            pass
        lay.addWidget(
            _field("Windows voice (offline)", self.tts_voice, "Only used by the Windows SAPI engine.")
        )

        lay.addStretch(1)
        return _scroll(page)

    def _build_model(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 14, 16, 16)
        lay.setSpacing(12)

        lay.addWidget(_section("Backend & model"))
        self.backend = QComboBox()
        self.backend.addItem("Auto — local GGUF first, then Ollama", "auto")
        self.backend.addItem("llama.cpp — bundled CUDA runtime", "llamacpp")
        self.backend.addItem("Ollama — local daemon", "ollama")
        lay.addWidget(
            _field(
                "Backend preference",
                self.backend,
                "Used when no valid model is saved. Choosing a model below always wins.",
            )
        )

        self.model_combo = QComboBox()
        for m in self.window.engine.available_models():
            suffix = "" if m.get("downloaded") else "  ·  not downloaded"
            self.model_combo.addItem(f"{m['label']}{suffix}", m["id"])
        lay.addWidget(
            _field(
                "Active model",
                self.model_combo,
                "Ships with Qwen2.5 7B and Qwen2.5-VL 3B. Download or delete files under Manage models.",
            )
        )

        lay.addWidget(_divider())
        lay.addWidget(_section("Sampling & context"))
        self.temperature = QDoubleSpinBox()
        self.temperature.setRange(0.0, 2.0)
        self.temperature.setSingleStep(0.05)
        self.temperature.setDecimals(2)
        lay.addWidget(_field("Temperature", self.temperature, "Lower is more factual; higher is more varied."))

        self.top_p = QDoubleSpinBox()
        self.top_p.setRange(0.0, 1.0)
        self.top_p.setSingleStep(0.05)
        self.top_p.setDecimals(2)
        lay.addWidget(_field("Top-p", self.top_p, "Nucleus sampling cutoff."))

        self.max_tokens = QSpinBox()
        self.max_tokens.setRange(64, 8192)
        self.max_tokens.setSingleStep(64)
        lay.addWidget(_field("Max reply length", self.max_tokens, "Token cap per reply."))

        self.context = QSpinBox()
        self.context.setRange(512, 32768)
        self.context.setSingleStep(512)
        self.context.setSuffix(" tokens")
        lay.addWidget(
            _field(
                "Context window",
                self.context,
                "Bigger holds more history and uses more VRAM. 4096 fits the 7B model in 8 GB; "
                "use 2048 for the 7B vision model.",
            )
        )

        self.gpu_layers = QSpinBox()
        self.gpu_layers.setRange(0, 999)
        self.gpu_layers.setToolTip("99 offloads every layer to the GPU; 0 runs on CPU.")
        lay.addWidget(
            _field("GPU layers (llama.cpp)", self.gpu_layers, "99 = all layers on the GPU. 0 = CPU only.")
        )

        lay.addWidget(_divider())
        lay.addWidget(_section("System prompt"))
        self.system_prompt = QPlainTextEdit()
        self.system_prompt.setFixedHeight(130)
        self.system_prompt.setPlaceholderText(
            "Leave empty to use Ember's built-in system prompt. Text here replaces it completely."
        )
        lay.addWidget(self.system_prompt)

        reload_note = QLabel(
            "Changing the model, context window or GPU layers unloads the current model so the "
            "next message reloads with the new plan."
        )
        reload_note.setWordWrap(True)
        reload_note.setStyleSheet(f"color:{theme.MUTED};font-size:8pt;")
        lay.addWidget(reload_note)

        lay.addStretch(1)
        return _scroll(page)

    def _build_safety(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 14, 16, 16)
        lay.setSpacing(12)

        lay.addWidget(_section("Capabilities"))
        self.actions = QCheckBox("System actions allowed (apps, web, files, shell, downloads, deletion)")
        lay.addWidget(self.actions)
        actions_note = QLabel(
            "Master gate for every tool. When unchecked the model is told tools are off and the "
            "tool layer refuses every call, whatever the model asks for."
        )
        actions_note.setWordWrap(True)
        actions_note.setStyleSheet(f"color:{theme.MUTED};font-size:8pt;")
        lay.addWidget(actions_note)

        self.web_results = QSpinBox()
        self.web_results.setRange(1, 10)
        lay.addWidget(_field("Search results per query", self.web_results))

        self.weather_units = QComboBox()
        self.weather_units.addItem("Metric — °C, km/h", "metric")
        self.weather_units.addItem("Imperial — °F, mph", "imperial")
        lay.addWidget(_field("Weather units", self.weather_units))

        lay.addWidget(_divider())
        lay.addWidget(_section("Deletion"))
        self.confirm_deletes = QCheckBox("Ask me to confirm every deletion")
        self.confirm_deletes.toggled.connect(self._update_confirm_note)
        lay.addWidget(self.confirm_deletes)
        self.confirm_note = QLabel("")
        self.confirm_note.setWordWrap(True)
        self.confirm_note.setStyleSheet(f"color:{theme.MUTED};font-size:8.5pt;")
        lay.addWidget(self.confirm_note)

        floor = QLabel(
            "Regardless of this switch: drive roots, Windows, System32, Program Files, ProgramData, "
            "your profile/AppData/Documents/Desktop/Downloads folders, Ember's own folder, symlinks, "
            "wildcards and missing paths are always refused. Permanent deletion (skipping the "
            "Recycle Bin) always asks first."
        )
        floor.setWordWrap(True)
        floor.setStyleSheet(f"color:{theme.MUTED};font-size:8pt;")
        lay.addWidget(floor)

        lay.addStretch(1)
        return _scroll(page)

    def _build_advanced(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(16, 14, 16, 16)
        lay.setSpacing(10)

        info = QLabel(
            "The complete config as JSON. Edit any key, add your own keys, or delete keys you "
            "added. If you edited this text, Save uses what is here; otherwise it saves the "
            "fields on the other tabs. Built-in keys you delete fall back to their defaults."
        )
        info.setWordWrap(True)
        info.setStyleSheet(f"color:{theme.MUTED};font-size:8.5pt;")
        lay.addWidget(info)

        self.json_edit = QPlainTextEdit()
        self.json_edit.setFont(QFont("Cascadia Mono", 9))
        self.json_edit.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.json_edit.textChanged.connect(self._on_json_edited)
        lay.addWidget(self.json_edit, 1)

        row = QHBoxLayout()
        btn_reload = QPushButton("Reload from saved config")
        btn_reload.clicked.connect(self._reload_json_from_config)
        btn_validate = QPushButton("Validate JSON")
        btn_validate.clicked.connect(lambda: self._validate_json(show_ok=True))
        self.json_status = QLabel("")
        self.json_status.setStyleSheet(f"color:{theme.MUTED};font-size:8.5pt;")
        row.addWidget(btn_reload)
        row.addWidget(btn_validate)
        row.addWidget(self.json_status, 1)
        lay.addLayout(row)

        path_note = QLabel(f"File on disk: {CONFIG_PATH}")
        path_note.setStyleSheet(f"color:{theme.MUTED};font-size:8pt;")
        path_note.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(path_note)
        return _scroll(page)

    # ---------------------------------------------------------------- loading
    def _load_from(self, data: dict) -> None:
        d = _merge_defaults(data)

        self.stt_enabled.setChecked(bool(d["stt_enabled"]))
        model = str(d.get("stt_model", "base.en"))
        idx = self.stt_model.findText(model)
        if idx >= 0:
            self.stt_model.setCurrentIndex(idx)
        else:
            self.stt_model.setEditText(model)
        _combo_set(self.stt_device, str(d.get("stt_device", "cpu")), "cpu")
        _combo_set(self.stt_compute, str(d.get("stt_compute_type", "int8")), "int8")
        self.stt_language.setText(str(d.get("stt_language", "en") or ""))
        _combo_set(self.mic_combo, _as_int(d.get("mic_device", -1), -1), -1)

        self.tts_enabled.setChecked(bool(d["tts_enabled"]))
        self.tts_rate.setValue(_as_int(d.get("tts_rate", 180), 180))
        self.tts_volume.setValue(int(round(_as_float(d.get("tts_volume", 1.0), 1.0) * 100)))
        _combo_set(self.tts_engine, str(d.get("tts_engine", "edge")), "edge")
        _combo_set(
            self.tts_edge_voice,
            str(d.get("tts_edge_voice", EDGE_DEFAULT_VOICE)),
            EDGE_DEFAULT_VOICE,
        )
        self.tts_pitch.setValue(_as_int(d.get("tts_pitch", 0), 0))
        _combo_set(self.tts_voice, str(d.get("tts_voice", "")), "")
        self._update_tts_controls()

        _combo_set(self.backend, str(d.get("backend", "auto")), "auto")
        mid = str(d.get("model_id", ""))
        if mid and self.model_combo.findData(mid) < 0:
            self.model_combo.addItem(f"{mid}  ·  saved id (not in current list)", mid)
        _combo_set(self.model_combo, mid, None)
        if self.model_combo.currentIndex() < 0 and self.model_combo.count():
            self.model_combo.setCurrentIndex(0)

        self.temperature.setValue(_as_float(d.get("temperature", 0.7), 0.7))
        self.top_p.setValue(_as_float(d.get("top_p", 0.9), 0.9))
        self.max_tokens.setValue(_as_int(d.get("max_tokens", 1024), 1024))
        self.context.setValue(_as_int(d.get("context", 4096), 4096))
        self.gpu_layers.setValue(_as_int(d.get("gpu_layers", 99), 99))
        self.system_prompt.setPlainText(str(d.get("system_prompt", "") or ""))

        self.actions.setChecked(bool(d.get("actions_enabled", True)))
        self.confirm_deletes.setChecked(bool(d.get("confirm_deletes", True)))
        self.web_results.setValue(_as_int(d.get("web_results", 5), 5))
        _combo_set(self.weather_units, str(d.get("weather_units", "metric")), "metric")
        self._update_confirm_note()

        if self._json_ready:
            self._render_json_from_form()
        self._snapshot = self._form_values()

    def _update_confirm_note(self) -> None:
        if self.confirm_deletes.isChecked():
            self.confirm_note.setText(
                "Recommended. Every deletion opens a dialog listing each exact path; items go to "
                "the Recycle Bin unless you tick the permanent box in that dialog."
            )
        else:
            self.confirm_note.setText(
                "Off: model-requested deletions go straight to the Recycle Bin with no dialog "
                "(still logged in Activity). Permanent deletion still always asks first."
            )

    def _update_tts_controls(self) -> None:
        edge = (self.tts_engine.currentData() or "edge") == "edge"
        self.tts_edge_voice.setEnabled(edge)
        self.tts_pitch.setEnabled(edge)
        self.tts_voice.setEnabled(not edge)

    # ------------------------------------------------------------------ json
    def _on_tab_changed(self, index: int) -> None:
        if self.tabs.widget(index) is self.tab_advanced and not self._json_dirty:
            self._render_json_from_form()

    def _render_json_from_form(self) -> None:
        data = CONFIG.as_dict()
        data.update(self._form_values())
        self._setting_json = True
        self.json_edit.setPlainText(json.dumps(data, indent=2, ensure_ascii=False))
        self._setting_json = False
        self._json_dirty = False
        self._json_ready = True
        self.json_status.setText("Synced with the form")
        self.json_status.setStyleSheet(f"color:{theme.MUTED};font-size:8.5pt;")
        self._snapshot = self._form_values()

    def _reload_json_from_config(self) -> None:
        self._json_dirty = False
        self._render_json_from_form()

    def _on_json_edited(self) -> None:
        if self._setting_json or self._loading:
            return
        self._json_dirty = True
        self.json_status.setText("Edited — not validated yet")
        self.json_status.setStyleSheet(f"color:{theme.ACCENT};font-size:8.5pt;")

    def _validate_json(self, show_ok: bool = False) -> dict | None:
        text = self.json_edit.toPlainText().strip()
        if not text:
            self.json_status.setText("Empty — nothing to validate")
            self.json_status.setStyleSheet(f"color:{theme.RED};font-size:8.5pt;")
            return None
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            self.json_status.setText(f"Invalid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})")
            self.json_status.setStyleSheet(f"color:{theme.RED};font-size:8.5pt;")
            return None
        if not isinstance(parsed, dict):
            self.json_status.setText("Invalid: the config must be a JSON object { … }")
            self.json_status.setStyleSheet(f"color:{theme.RED};font-size:8.5pt;")
            return None
        if show_ok:
            self.json_status.setText(f"Valid JSON — {len(parsed)} top-level keys")
            self.json_status.setStyleSheet(f"color:{theme.GREEN};font-size:8.5pt;")
        return parsed

    # ------------------------------------------------------------------ form
    def _form_values(self) -> dict:
        return {
            "stt_enabled": self.stt_enabled.isChecked(),
            "stt_model": (self.stt_model.currentText() or "base.en").strip(),
            "stt_device": self.stt_device.currentData() or "cpu",
            "stt_compute_type": self.stt_compute.currentData() or "int8",
            "stt_language": self.stt_language.text().strip(),
            "mic_device": int(self.mic_combo.currentData() if self.mic_combo.currentData() is not None else -1),
            "tts_enabled": self.tts_enabled.isChecked(),
            "tts_rate": int(self.tts_rate.value()),
            "tts_volume": round(self.tts_volume.value() / 100.0, 2),
            "tts_voice": self.tts_voice.currentData() or "",
            "tts_engine": self.tts_engine.currentData() or "edge",
            "tts_edge_voice": self.tts_edge_voice.currentData() or EDGE_DEFAULT_VOICE,
            "tts_pitch": int(self.tts_pitch.value()),
            "backend": self.backend.currentData() or "auto",
            "model_id": self.model_combo.currentData() or "",
            "temperature": round(float(self.temperature.value()), 2),
            "top_p": round(float(self.top_p.value()), 2),
            "max_tokens": int(self.max_tokens.value()),
            "context": int(self.context.value()),
            "gpu_layers": int(self.gpu_layers.value()),
            "system_prompt": self.system_prompt.toPlainText().strip(),
            "actions_enabled": self.actions.isChecked(),
            "confirm_deletes": self.confirm_deletes.isChecked(),
            "web_results": int(self.web_results.value()),
            "weather_units": self.weather_units.currentData() or "metric",
        }

    def _restore_defaults(self) -> None:
        self._load_from(copy.deepcopy(DEFAULTS))
        self.hint.setText("Defaults loaded — click Save changes to apply them.")

    # ------------------------------------------------------------------ save
    def _on_save(self) -> None:
        raw = CONFIG.as_dict()
        if self._json_ready and self._json_dirty:
            parsed = self._validate_json(show_ok=False)
            if parsed is None:
                self.tabs.setCurrentWidget(self.tab_advanced)
                self.hint.setText("Fix the JSON error shown on the Advanced tab before saving.")
                return
            raw = parsed
            # Form fields edited after the JSON was rendered still count; untouched form
            # fields defer to whatever the JSON says (which is how any key can be edited).
            form = self._form_values()
            for key, value in form.items():
                if value != self._snapshot.get(key):
                    raw[key] = value
            merged = _coerce_config_types(_merge_defaults(raw))
        else:
            merged = _coerce_config_types(_merge_defaults(raw))
            merged.update(self._form_values())
        self.values = merged
        self.accept()
