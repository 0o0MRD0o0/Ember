# Changelog

## v1.0.0 — 2026-12-17

First finished release of **Ember**, a fully local Windows desktop assistant.

### Highlights

- **Local LLM chat + vision** — Qwen2.5 7B / 3B / 1.5B text and Qwen2.5-VL 3B / 7B vision through llama.cpp (`llama-server.exe`, CUDA 12.4, Pascal-safe `-fa off`), plus optional Ollama backend.
- **Hands-free voice** — one-click continuous listening with RMS voice-activity detection, auto-stop on ~1 s silence, auto-transcribe with faster-whisper, auto-send to chat, and automatic mic pause while Ember thinks or speaks.
- **Natural speech** — Microsoft Neural TTS through `edge-tts` with selectable voices and pitch, automatic offline fallback to Windows SAPI5.
- **Real PC control** — 15 tools: `open_app`, `open_url`, `web_search`, `run_command` (PowerShell), `write_file`, `read_file`, `download_file`, `open_path`, `list_directory`, `find_files`, `get_time`, `system_status`, `get_weather`, guarded `delete_paths` (Recycle Bin + confirmation dialog) and `uninstall_app` (vendor uninstaller + UAC).
- **Vision model tool calling** — bundled `app/llm/templates/qwen25_vl_tools.jinja` gives Qwen2.5-VL native tool-call support alongside image/video tokens (the stock GGUF template has `supports_tools=false`).
- **Honest replies** — guards strip phantom uninstall/delete claims and false "I can't open applications" refusals from history, retry the model with a tool reminder, and replace unbacked claims with real tool outcomes.
- **Full settings UI** — `Ctrl+,` edits every value in `config.json` (voice, STT, model, generation, context, GPU layers, backend, system prompt, actions, search, weather, raw JSON), with live apply.
- **Reproducible setup** — `install.ps1` creates the venv, installs requirements, fetches the llama.cpp CUDA runtime and models, and writes a desktop shortcut.

### Verification

All checks pass on Windows 11 + GTX 1080 8 GB:

- `main.py --check`, `main.py --smoke`
- `scripts/test_tools.py`, `test_pc_tools.py`, `test_claims.py`, `test_agent.py`
- `scripts/test_vl_tools.py`, `test_vision.py`, `test_ui_flow.py`, `test_settings.py`
- `scripts/test_hands_free.py`, `test_speech.py`, `test_tts.py`, `test_apps.py`, `test_delete_flow.py`
