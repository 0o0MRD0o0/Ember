# Ember — Local Desktop Assistant

A native Windows desktop app (PySide6/Qt) that runs an LLM, speech-to-text and text-to-speech entirely on this PC. Built for a **GTX 1080 (8 GB VRAM)** — no browser tab, no CMD window, no cloud LLM calls.

[![Version](https://img.shields.io/badge/version-1.0.0-orange)](https://github.com/0o0MRD0o0/Ember/releases/tag/v1.0.0)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

![Ember UI](docs/screenshot.png)

```
Ember/
├── Ember.vbs            ← double-click to launch (silent, no console)
├── Ember.bat            ← launch with console attached (debugging)
├── main.py              ← entry point (+ --check, --smoke)
├── install.ps1          ← reproducible setup script
├── config.json          ← saved settings (created at first run, not tracked)
├── app/
│   ├── config.py, paths.py, logging_setup.py
│   ├── llm/             ← backends, model catalog, downloads, prompts, chat engine, chat templates
│   ├── stt/             ← mic recorder, VAD, faster-whisper engine, Buzz bridge
│   ├── tts/             ← Microsoft Neural TTS + SAPI fallback
│   ├── tools/           ← apps, URLs, search, shell, files, downloads, guarded delete/uninstall
│   └── ui/              ← main window, widgets, dialogs, theme, workers
├── models/              ← GGUF weights (downloaded by install.ps1, not tracked)
├── runtime/llama/       ← bundled llama.cpp CUDA build (downloaded, not tracked)
├── logs/                ← ember.log, llama-server.log (not tracked)
├── data/history.json    ← last conversation (not tracked)
└── scripts/             ← headless verification scripts
```

## Quick start

Requirements: Windows 10/11 (x64), Python 3.12 on PATH, and an NVIDIA GPU with a recent driver (the bundled runtime is CUDA 12.4; tested on a GTX 1080 8 GB).

1. Clone or download this repository.
2. In the project folder, run:

   ```
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   ```

   This creates `.venv`, installs the Python packages, downloads llama.cpp CUDA **b13398** into `runtime\llama`, fetches **Qwen2.5 7B Instruct Q4_K_M** into `models\`, and creates a desktop shortcut. Pass `-Model qwen2.5-vl-3b-q4km` to fetch the vision model + projector instead, or download any catalog model later from **Manage models…**.
3. Double-click **Ember.vbs** (or the new **Ember** desktop shortcut).

## Launch

Double-click **`Ember.vbs`** (or the **Ember shortcut on the Desktop**). It starts `pythonw.exe main.py`, so only the dark app window appears.

If you ever need the console for error output: `Ember.bat`.
Manual start: `.venv\Scripts\python.exe main.py`.

Keyboard: `Enter` send · `Shift+Enter` newline · `Ctrl+M` microphone · `Ctrl+,` settings · `Ctrl+L` new chat · `Ctrl+V` paste an image from the clipboard into the composer.

## What is installed

| Piece | Detail |
|---|---|
| Python | 3.12.10 venv at `.venv` (PySide6 6.12, faster-whisper 1.2, sounddevice, requests, BeautifulSoup, pywin32, psutil, pillow) |
| LLM runtime | llama.cpp **b13398** CUDA 12.4 x64 build in `runtime/llama` (with bundled CUDA runtime DLLs) |
| Chat model | `models/Qwen2.5-7B-Instruct-Q4_K_M.gguf` (4.68 GB) — default |
| Vision model | `models/Qwen2.5-VL-3B-Instruct-Q4_K_M.gguf` (1.93 GB) + `mmproj-Qwen2.5-VL-3B-Instruct-f16.gguf` (1.34 GB) |
| STT | faster-whisper (`base.en` by default, CPU int8) — downloads its ~150 MB model to `models/whisper` on first use |
| TTS | **Microsoft Neural TTS** via `edge-tts` (natural, human voice; needs internet) with automatic fallback to Windows SAPI5 (offline, robotic). Audio decoded with `miniaudio` and played with `sounddevice` — no ffmpeg needed |
| Optional | Ollama 0.40.22 is detected and exposed as a second backend (`qwen2.5:7b`, `qwen3:8b` appear in the model picker) |
| Buzz | Detected at `%LOCALAPPDATA%\Programs\Buzz`; reported in the activity log. Ember transcribes with faster-whisper (same Whisper family, CTranslate2 runtime) |

Pascal note: the GTX 1080 has no flash-attention kernels. Ember always starts `llama-server` with `-fa off`. When Ollama holds VRAM, Ember asks Ollama to unload before loading a llama.cpp model.

## UI controls

Left sidebar, top to bottom:

- **Voice input** switch — arms/disarms the microphone button. Off = typing only.
- **Voice output** switch — mutes/unmutes spoken replies instantly (also stops current speech). Off = text only.
- **Microphone selector** + level meter — choose the input device; the meter shows live input level while listening.
- **System actions** switch — master gate for every tool (apps, web, files, shell, downloads, deletion). When off, the model is told the tools are unavailable and the tool layer refuses to execute them.
- **Model selector** — lists every local GGUF in the catalog, custom `models/*.gguf` files, and Ollama models. Non-downloaded entries are tagged. Selecting a model loads it on the next message.
- **Manage models…** — download from Hugging Face with progress, delete files, open the models folder; shows the VRAM warning per model.

Composer (bottom):

- **🖼 attach** — pick an image for the next message. Chips above the input show a thumbnail; `✕` or sending clears it. Paste from clipboard works too.
- **Text box** — Enter sends, Shift+Enter newline, auto-grows.
- **🎙 mic** — hands-free conversation: click once and just speak. When you pause for about 1 second, Ember closes the utterance automatically, transcribes it, and **sends it straight to the chat for a reply** — no second click and no Enter needed. It keeps listening for your next sentence. Click the mic again (or Ctrl+M) to stop. While Ember is thinking or speaking, the mic is paused so it never transcribes its own voice; it resumes automatically when the reply finishes.
- **Send / Stop** — while a reply streams, **Stop** appears in the top bar.

Top bar: conversation title, **Activity** toggle (opens the scrolling action log: tool calls, STT results, deletions, errors), **Stop**, status text.
Sidebar chips show state (idle/thinking/writing/acting) and live VRAM (`VRAM 5.2/8.0 GB`). Status bar shows per-turn tokens/sec.

## How a message flows

1. **Input** — text from the composer, a transcript from the mic, and/or an attached image.
2. **Model** — the active model is loaded into `llama-server` (or Ollama) via the GPU. Vision models receive the image as a data URL. If you attach an image while a text-only model is selected, Ember automatically switches the model picker to a downloaded vision model (Qwen2.5-VL 3B) and logs *"Image needs vision — switched model to …"* in Activity. Send checks again, so an image can never be sent to a text-only model.
3. **Tools** — tools are offered as OpenAI-style function schemas (`--jinja` template on llama.cpp). Some GGUFs (Qwen2.5-VL) ship a chat template with no tool support, so llama.cpp ignores the schemas; for those Ember passes `--chat-template-file app/llm/templates/qwen25_vl_tools.jinja` (Qwen2.5 tool-call XML + the VL image/video tokens). The model can chain up to 10 tool rounds; each call/result is logged in the Activity panel. If the model replies with plain text instead, that is the answer.
4. **Output** — tokens stream into the chat bubble, then the final text is spoken if Voice output is on.

## Tools

| Tool | What it does |
|---|---|
| `open_app` | Launches known apps by alias (chrome, firefox, edge, notepad, calculator, paint, explorer, terminal, task manager, vscode, spotify, discord, steam, word/excel/outlook…) and falls back to a Start-menu scan. |
| `open_url` | Opens an http/https URL in the default browser (no other schemes). |
| `web_search` | Bing HTML search, returns up to `web_results` titles/URLs/snippets (redirect URLs are decoded). To open Google results in the browser, `open_url` with `https://www.google.com/search?q=...`. |
| `run_command` | **Full PC access.** Runs a PowerShell command non-interactively and returns the exit code plus stdout/stderr (clipped). Default folder is the user's home; pass `cwd` for a project folder. Default timeout 120 s (max 600 s); on timeout the process tree is killed. Use it to build/run/test apps, install packages, move or copy files, start programs or change settings. |
| `write_file` | Create or overwrite a UTF-8 text file (source code, scripts, configs); creates parent folders. `append=true` appends. |
| `read_file` | Read a text file (default 4000 chars, max 12000); rejects binary files; recognizes UTF-8/UTF-16. |
| `download_file` | Download an http/https URL to disk (default: `Downloads`, or an explicit file/folder destination). Streams to a `.part` file then renames; keeps existing files and adds ` (1)` unless `overwrite=true`. |
| `get_weather` | Open-Meteo current conditions + 3-day forecast; `auto` geolocates via ip-api/ipinfo. |
| `open_path` | Opens an existing file or folder with the Windows default handler. |
| `list_directory` | Lists a folder (folders first, cap 120 entries). |
| `find_files` | Recursive name search under a folder (`*.pdf`, `invoice*`), capped at 100 results / 6 s. |
| `delete_paths` | **Guarded.** Builds a `DeleteRequest`, shows the confirmation dialog with every exact path, type and size. Always Recycle Bin unless you tick "Delete permanently" in the dialog. Not for uninstalling programs. |
| `uninstall_app` | **Proper uninstall.** Reads the Windows `Uninstall` registry keys (HKLM 64/32 + HKCU), fuzzy-matches the program name, asks you to confirm in a dialog, then launches the vendor's registered `UninstallString` through `ShellExecuteEx` (UAC-capable) and waits for it. Reports whether the Installed apps entry disappeared. Never deletes program folders by hand. |
| `get_time` | Local date/time. |
| `system_status` | CPU, RAM, disk free, GPU/VRAM via nvidia-smi. |

### Doing things on the PC

The model can now actually act, not just talk. Example asks: "download the latest Python installer", "delete my old screenshots folder" (confirmation dialog), "search Google for the weather" or "open Google for this", "build me a calculator app" — for an app it creates a project folder under your home folder, writes the source with `write_file`, then builds/runs/tests it with `run_command` and reports the real output. `run_command` is real PowerShell, so anything scriptable on the machine is in reach; the System actions switch still gates every tool. `delete_paths` keeps its confirmation dialog, and `uninstall_app` still runs the vendor's uninstaller. The vision model (Qwen2.5-VL 3B) gets the same tools through Ember's bundled tool-template override.

### Uninstalling programs

Ask Ember to uninstall an app by name (e.g. "uninstall Discord"). It calls `uninstall_app`, which lists the registry-installed programs and shows a confirmation dialog with the name, version, publisher, install folder, and the exact uninstall command. On **Uninstall**, it runs the program's own uninstaller — the same one Windows Settings → Apps → Installed apps uses. Some uninstallers open their own window or ask for administrator permission; finish them there. If several programs match, Ember lists the candidates and asks which one. If a program has no registered uninstaller, nothing is deleted and Ember points you to Settings → Apps.

**No phantom successes.** A small local model can start narrating "The app has been uninstalled successfully." without calling any tool — and once a few of those lines are in the chat history it copies the pattern. Ember prevents that at three layers: (1) assistant history lines that claim an uninstall/delete without a recorded successful tool (`tools_ok`) are stripped from the context sent to the model; (2) if a reply still claims success while no destructive tool succeeded this turn, the engine refuses to show the claim — it asks the model again with a correction note, then runs the real `uninstall_app`/`delete_paths` path; (3) if the tool failed or you cancelled the dialog, a success claim is replaced with the tool's actual error. The system prompt also forbids claiming an action that no tool result confirmed. The same guard covers false "I don't have the ability to open applications / act on your desktop" refusals: while System actions are enabled those history lines are scrubbed, and a refused reply gets one reminder that the tools are live before an honest fallback replaces it.

### Deletion safety (hard gates, not prompt rules)

1. The tool layer requires a confirmation callback. Without one, `delete_paths` **refuses** — it cannot delete from a headless or scripted path.
2. The dialog lists each resolved absolute path with kind and size; Cancel is the default; "permanent" is a separate unchecked box.
3. `tools/safety.py` rejects drive roots, `C:\Windows`, `System32`, Program Files, ProgramData, the user profile/AppData/Documents/Desktop/Downloads roots, Ember's own directory, symlinks, wildcards, and anything that does not exist.
4. Children of a listed folder are deduplicated so nothing is double-counted.
5. Voice transcripts are sent to chat automatically while hands-free listening is armed, but destructive deletes still must go through the `delete_paths` confirmation dialog.
6. Recycle Bin deletions use `SHFileOperationW(FOF_ALLOWUNDO)` so they can be restored from Windows.

## Models and 8 GB VRAM

| Catalog model | Disk | Fits 8 GB? |
|---|---|---|
| Qwen2.5 7B Instruct Q4_K_M | 4.68 GB | Yes — the default (~7.3 GB with 4k context) |
| Qwen2.5 3B Instruct Q4_K_M | 1.93 GB | Yes, fast |
| Qwen2.5 1.5B Instruct Q4_K_M | 0.99 GB | Yes, fastest |
| Qwen2.5-VL 3B Q4_K_M + mmproj f16 | 3.27 GB | Yes — image understanding (~4.3 GB with 4k context) |
| Qwen2.5-VL 7B Q4_K_M + mmproj f16 | 6.04 GB | Tight — use 2k context, close other GPU apps |

- Add any Hugging Face GGUF manually by dropping it in `models\` — it appears in the picker as a local file. Vision requires a `mmproj*.gguf` next to it.
- Qwen2.5-VL GGUFs from ggml-org ship a chat template without tool support (`supports_tools=false` on `/props`). Ember overrides it with `--chat-template-file app/llm/templates/qwen25_vl_tools.jinja` — Qwen2.5's native `<tool_call>` format plus the VL image/video tokens — so the vision model can use the PC tools too. Other models keep their own template.
- Context window lives in **Settings → Model** (any value 512–32768). Lowering it to 2048 is the fastest way to free VRAM for vision or bigger models.
- The sidebar shows live VRAM; if load fails, the error bubble explains whether it was OOM, CUDA init, unsupported architecture, or a partial/corrupt file.
- A partially downloaded file is never treated as ready (size check against the catalog).

## Multiple backends

- `llamacpp` (default for catalog GGUFs): `llama-server.exe` on a random localhost port, `-ngl 99 -fa off --jinja -np 1`.
- `ollama`: if the Ollama daemon is running, its models show up as `name · Ollama` and use `/api/chat` (tools + images supported). Ember unloads Ollama models when switching to a llama.cpp model.

## Settings (`Ctrl+,`)

Every value in `config.json` is editable from the Settings window. **Save changes** writes `config.json` and applies the values to the running app immediately; changing the model, backend, context window or GPU layers unloads the current model and reloads it on the next message.

- **Voice** — voice input on/off, Whisper model (type any faster-whisper name), device (CPU / CUDA), compute type, spoken language (blank = auto-detect), microphone device, voice output on/off, **voice engine** (Microsoft Neural — natural, human, needs internet / Windows SAPI — offline, robotic), speaking rate (80–320 wpm), volume (0–100 %), **neural voice** (Aria, Jenny, Ava, Emma, Guy, Andrew, Christopher, Eric, Brian, Sonia, Libby, Ryan, Natasha, William, Clara, Liam, Emily, Neerja), **neural pitch** (−50…+50 Hz), and the offline Windows voice (only used by SAPI). The neural-only fields grey out when SAPI is chosen, and the Windows voice grey out when Neural is chosen. If a neural request fails (offline), Ember automatically falls back to SAPI.
- **Model** — backend preference (`auto` / `llamacpp` / `ollama`), active model, temperature, top-p, max reply tokens, context window (512–32768), GPU layers, custom system prompt (empty = built-in prompt).
- **Actions & Safety** — master System actions toggle (gates every tool including shell, file writes and downloads), search results per query, metric/imperial weather units, and **Ask me to confirm every deletion**. With confirmation off, model-requested deletions go straight to the Recycle Bin with no dialog (still logged in Activity); permanent deletion and all protected-path refusals stay enforced. `run_command` executes PowerShell without a dialog, so turn the master switch off when you want the model to be talk-only.
- **Advanced JSON** — the whole `config.json` as editable text. Change any key, add your own keys (kept and persisted), or delete keys you added. `Validate JSON` checks syntax; if the JSON is invalid, Save refuses and switches to this tab without closing. When you edited the JSON, its values win for every field you did not also change on another tab. Built-in keys removed from the JSON fall back to their defaults. `Restore defaults` fills the form with built-in defaults without saving until you press Save.

## Self-tests

```
.venv\Scripts\python.exe main.py --check          # imports, model inventory, backend status
.venv\Scripts\python.exe main.py --smoke          # builds the full UI offscreen and exits
.venv\Scripts\python.exe scripts\test_tools.py    # read-only tools + deletion gate + safety refusals
.venv\Scripts\python.exe scripts\test_pc_tools.py # shell, write/read files, downloads, mini app build/run
.venv\Scripts\python.exe scripts\test_agent.py    # real tool-calling loop through the LLM
.venv\Scripts\python.exe scripts\test_llm.py      # load + stream + VRAM report
.venv\Scripts\python.exe scripts\test_vision.py   # synthetic image -> Qwen2.5-VL answer
.venv\Scripts\python.exe scripts\test_vl_tools.py # Qwen2.5-VL tool calls via bundled template: get_time, open_app, scrubbed history, vision
.venv\Scripts\python.exe scripts\test_speech.py   # SAPI speech -> WAV -> faster-whisper transcript + mic list
.venv\Scripts\python.exe scripts\test_hands_free.py  # VAD endpointing + one-click hands-free mic state machine (headless)
.venv\Scripts\python.exe scripts\test_delete_flow.py  # model-driven delete: approve + cancel paths
.venv\Scripts\python.exe scripts\test_apps.py    # installed-app scan + registry uninstaller end-to-end (fake HKCU app)
.venv\Scripts\python.exe scripts\test_claims.py  # phantom-success guard: detection, history scrub, retry, cancel, fake-app uninstall
.venv\Scripts\python.exe scripts\test_tts.py     # neural TTS render -> Whisper round-trip, playback, stop, SAPI fallback
.venv\Scripts\python.exe scripts\test_ui_flow.py  # offscreen UI: text turn, tool call, vision turn, transcript insert
.venv\Scripts\python.exe scripts\test_settings.py # settings dialog: edit, TTS engine controls, JSON add/edit, invalid JSON block, live apply, vision auto-switch, restore
.venv\Scripts\python.exe scripts\ui_preview.py    # renders logs\ui_preview.png with real Windows fonts
.venv\Scripts\python.exe scripts\settings_preview.py  # renders logs\settings_*.png for each Settings tab
```

## Troubleshooting

- **Logs**: `logs\ember.log` (app) and `logs\llama-server.log` (model runtime, last launch).
- **"CUDA initialization failed"** — the driver or the bundled CUDA DLLs are missing from `runtime\llama`; re-run `install.ps1`.
- **OOM while loading** — close GPU apps (Ollama, browsers with hardware acceleration), lower context to 2048, or use a smaller quantization/model.
- **No microphone** — Windows Settings → Privacy → Microphone → allow desktop apps. If the mic opens but no levels move, run `scripts\mic_probe.py`: **"ZERO frames"** means the device endpoint is accepting the open but Windows is receiving no audio from it (cable/port/hardware mute or a dead device) — replug it, test the Windows input bar, or plug another mic and hit **⟳** next to the microphone dropdown. **"digital silence"** means the device or OS input is muted. Click the mic button and wait 2.5 s: Ember warns in the status bar if the open device delivered zero frames or only digital silence.
- **First transcription is slow** — faster-whisper downloads `base.en` (~150 MB) into `models\whisper` once.
- **Speech silent** — check the Voice output switch and the Windows volume mixer. The default Neural engine needs internet: the text is sent to Microsoft's neural TTS service to synthesize each sentence, then the audio plays locally. Offline, Ember falls back to Windows SAPI (the offline voice), or switch Voice engine to SAPI yourself. SAPI uses the default output device.

## Rebuilding the environment elsewhere

`powershell -ExecutionPolicy Bypass -File .\install.ps1` recreates the venv, installs requirements, downloads the llama.cpp CUDA build, fetches the 7B model, and writes the desktop shortcut. Flags: `-SkipLlama`, `-SkipModels`, `-Model qwen2.5-3b-q4km`.

## License

MIT — see [LICENSE](LICENSE).
