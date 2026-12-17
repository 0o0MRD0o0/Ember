"""Tool schemas + dispatch. The model only ever sees these names."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable

from ..config import CONFIG
from ..logging_setup import get_logger
from . import apps, files, safety, shell, system

log = get_logger("tools")

MAX_RESULT_CHARS = 6000


@dataclass
class ToolContext:
    actions_enabled: bool = True
    confirm_delete: Callable[[files.DeleteRequest], tuple[bool, bool] | None] | None = None
    confirm_uninstall: Callable[[dict], bool] | None = None
    on_event: Callable[[str, str], None] | None = None  # (kind, text)
    web_results: int = 5

    def emit(self, kind: str, text: str) -> None:
        if self.on_event:
            try:
                self.on_event(kind, text)
            except Exception:  # noqa: BLE001
                pass


TOOL_SCHEMAS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "open_app",
            "description": "Launch a desktop application on this Windows PC (browser, editor, calculator, Spotify, Steam, etc.).",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "App name, e.g. 'chrome', 'notepad', 'spotify'."}
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_url",
            "description": "Open a website in the default browser.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Full URL, e.g. https://youtube.com"}
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": (
                "Search the web and return titles, URLs and snippets. Use for current facts, news, "
                "prices. If the user wants Google opened in their browser, use open_url with "
                "https://www.google.com/search?q=their+query."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search terms."}
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": (
                "Run a PowerShell command on this Windows PC and return exit code, stdout and stderr. "
                "Use this to do almost anything: build, run or test apps, install packages, move or "
                "copy files, start programs, change settings. For source files, write_file is easier "
                "and safer than shell quoting. Default folder is the user's home; pass cwd for a "
                "project folder. Commands are non-interactive and killed after the timeout."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "PowerShell command or script."},
                    "cwd": {"type": "string", "description": "Working folder, e.g. C:\\Users\\me\\Projects\\app."},
                    "timeout": {"type": "integer", "description": "Seconds before kill, default 120, max 600."},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": (
                "Create or overwrite a text file (source code, scripts, configs, notes). Missing "
                "parent folders are created. Set append=true to add to an existing file."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File path, absolute or ~/..."},
                    "content": {"type": "string", "description": "Full UTF-8 text to write."},
                    "append": {"type": "boolean", "description": "Append instead of overwriting."},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read the text contents of a file on this PC.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "File path, absolute or ~/..."},
                    "max_chars": {"type": "integer", "description": "Max characters, default 4000, max 12000."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "download_file",
            "description": (
                "Download a file from an http/https URL onto this PC. Default folder is Downloads; "
                "pass destination (a file path or folder) to choose where. Existing files are kept "
                "and the new copy gets a number unless overwrite=true."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Direct http/https URL."},
                    "destination": {"type": "string", "description": "Target file or folder (optional)."},
                    "overwrite": {"type": "boolean", "description": "Overwrite an existing file."},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Current weather and 3-day forecast for a place. Use 'auto' for the user's approximate location.",
            "parameters": {
                "type": "object",
                "properties": {
                    "location": {"type": "string", "description": "City name, or 'auto'."}
                },
                "required": ["location"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_path",
            "description": "Open a local file or folder with its default Windows program.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute path or one starting with ~."}
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_directory",
            "description": "List the contents of a folder.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Folder path."},
                    "limit": {"type": "integer", "description": "Max entries, default 120."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_files",
            "description": "Find files or folders by name pattern under a folder (e.g. '*.pdf').",
            "parameters": {
                "type": "object",
                "properties": {
                    "root": {"type": "string", "description": "Folder to search in."},
                    "pattern": {"type": "string", "description": "Name pattern such as '*.png' or 'invoice*'."},
                    "limit": {"type": "integer", "description": "Max results, default 100."},
                },
                "required": ["root", "pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_paths",
            "description": (
                "Delete files or folders. ALWAYS requires the user to confirm the exact paths in a "
                "dialog; the app sends them to the Recycle Bin unless the user explicitly chooses "
                "permanent deletion. Never call this without the user asking for a deletion. "
                "Do NOT use this to uninstall an installed application — use uninstall_app instead."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "paths": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Exact absolute paths to delete.",
                    },
                    "permanent": {
                        "type": "boolean",
                        "description": "Only true if the user explicitly asked to bypass the Recycle Bin.",
                    },
                },
                "required": ["paths"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "uninstall_app",
            "description": (
                "Properly uninstall an installed Windows program the same way Settings > Apps does: "
                "finds its registered uninstaller and runs it after the user confirms. Use this "
                "instead of delete_paths whenever the user asks to uninstall or remove an "
                "application. If several programs match, it returns candidates and you call it "
                "again with the chosen app_id. Never delete an application's folder by hand."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "app": {
                        "type": "string",
                        "description": "Program name as the user said it, e.g. 'Discord' or 'Steam'.",
                    },
                    "app_id": {
                        "type": "string",
                        "description": "Optional exact app_id returned by a previous uninstall_app call.",
                    },
                },
                "required": ["app"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_time",
            "description": "Current local date and time.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "system_status",
            "description": "CPU, RAM, disk and GPU/VRAM status of this machine.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]

TOOL_NAMES = {t["function"]["name"] for t in TOOL_SCHEMAS}

# Shown in the UI activity log, not to the model.
TOOL_LABELS = {
    "open_app": "Launch app",
    "open_url": "Open website",
    "web_search": "Web search",
    "run_command": "Run command",
    "write_file": "Write file",
    "read_file": "Read file",
    "download_file": "Download file",
    "get_weather": "Weather",
    "open_path": "Open file",
    "list_directory": "List folder",
    "find_files": "Find files",
    "delete_paths": "Delete",
    "uninstall_app": "Uninstall app",
    "get_time": "Clock",
    "system_status": "System status",
}


def schemas(enabled: bool) -> list[dict]:
    return TOOL_SCHEMAS if enabled else []


def execute(name: str, raw_args: str | dict, ctx: ToolContext) -> dict:
    if name not in TOOL_NAMES:
        return {"ok": False, "error": f"Unknown tool: {name}"}
    if not ctx.actions_enabled:
        return {
            "ok": False,
            "error": "System actions are switched off in the app. Ask the user to enable them.",
        }

    args: dict[str, Any]
    if isinstance(raw_args, dict):
        args = raw_args
    else:
        try:
            args = json.loads(raw_args or "{}")
        except json.JSONDecodeError:
            return {"ok": False, "error": f"Arguments were not valid JSON: {raw_args[:200]}"}
    if not isinstance(args, dict):
        return {"ok": False, "error": "Arguments must be a JSON object."}

    try:
        result = _dispatch(name, args, ctx)
    except safety.UnsafePath as exc:
        result = {"ok": False, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001 - tool errors belong in the transcript
        log.exception("tool %s failed", name)
        result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    ctx.emit("tool", f"{TOOL_LABELS.get(name, name)}: {_short(result)}")
    return result


def _dispatch(name: str, args: dict, ctx: ToolContext) -> dict:
    if name == "open_app":
        return system.open_app(str(args.get("name", "")))
    if name == "open_url":
        return system.open_url(str(args.get("url", "")))
    if name == "web_search":
        return system.web_search(str(args.get("query", "")), int(args.get("limit") or ctx.web_results))
    if name == "run_command":
        return shell.run_command(
            str(args.get("command", "")),
            str(args.get("cwd") or ""),
            args.get("timeout") or 120,
        )
    if name == "write_file":
        content = args.get("content")
        return files.write_file(
            str(args.get("path", "")),
            "" if content is None else str(content),
            bool(args.get("append")),
        )
    if name == "read_file":
        return files.read_file(str(args.get("path", "")), args.get("max_chars") or 4000)
    if name == "download_file":
        return system.download_file(
            str(args.get("url", "")),
            str(args.get("destination") or ""),
            bool(args.get("overwrite")),
        )
    if name == "get_weather":
        return system.get_weather(str(args.get("location", "auto")))
    if name == "open_path":
        return system.open_path(str(args.get("path", "")))
    if name == "list_directory":
        return files.list_directory(str(args.get("path", "")), int(args.get("limit") or 120))
    if name == "find_files":
        return files.find_files(
            str(args.get("root", "")), str(args.get("pattern", "*")), int(args.get("limit") or 100)
        )
    if name == "get_time":
        return system.get_time()
    if name == "system_status":
        return system.system_status()
    if name == "delete_paths":
        return _delete(args, ctx)
    if name == "uninstall_app":
        return _uninstall(args, ctx)
    return {"ok": False, "error": f"Unhandled tool: {name}"}


def _delete(args: dict, ctx: ToolContext) -> dict:
    raw_paths = args.get("paths") or []
    if isinstance(raw_paths, str):
        raw_paths = [raw_paths]
    if not isinstance(raw_paths, list) or not raw_paths:
        return {"ok": False, "error": "No paths supplied."}

    request = files.build_delete_request([str(p) for p in raw_paths])
    wants_permanent = bool(args.get("permanent"))
    confirm_required = bool(CONFIG.get("confirm_deletes", True)) or wants_permanent

    if not confirm_required:
        # The operator switched the confirmation prompt off in Settings.
        # Deletions now go straight to the Recycle Bin (never permanent) and are still logged.
        result = files.delete_paths(request, permanent=False)
        ctx.emit("delete", f"Recycle Bin (confirmation off): {request.summary()}")
        return result

    # Hard gate: no confirmation channel means no deletion, full stop.
    if ctx.confirm_delete is None:
        return {
            "ok": False,
            "error": (
                "Deletion is blocked because no interactive confirmation is available. "
                "Nothing was deleted."
            ),
        }

    decision = ctx.confirm_delete(request)
    if not decision:
        return {"ok": False, "cancelled": True, "error": "The user cancelled the deletion. Nothing was deleted."}

    approved, permanent = decision
    if not approved:
        return {"ok": False, "cancelled": True, "error": "The user cancelled the deletion. Nothing was deleted."}

    result = files.delete_paths(request, permanent=bool(permanent))
    ctx.emit("delete", f"{'Permanent' if permanent else 'Recycle Bin'}: {request.summary()}")
    return result


def _uninstall(args: dict, ctx: ToolContext) -> dict:
    query = str(args.get("app") or "").strip()
    app_id = str(args.get("app_id") or "").strip()
    app: apps.InstalledApp | None = None
    if app_id:
        app = apps.get_app(app_id)
        if app is None:
            return {
                "ok": False,
                "error": "That app_id is not installed any more. Call uninstall_app again with the app name.",
            }
    else:
        if not query:
            return {"ok": False, "error": "No application name supplied."}
        matches = apps.find_apps(query)
        if not matches:
            return {
                "ok": False,
                "error": f"No installed program matches '{query}'. Ask the user for the exact name in Settings > Apps.",
            }
        if len(matches) > 1:
            return {
                "ok": False,
                "needs_choice": True,
                "error": (
                    f"{len(matches)} installed programs match '{query}'. Ask the user which one "
                    "they mean, then call uninstall_app again with that app_id."
                ),
                "candidates": [m.brief() for m in matches],
            }
        app = matches[0]

    plan = app.plan()
    if not plan["command"]:
        return {
            "ok": False,
            "error": (
                f"{app.name} has no registered uninstaller. Use Settings > Apps > Installed apps. "
                "Nothing was deleted."
            ),
            "app": app.brief(),
        }
    if ctx.confirm_uninstall is None:
        return {
            "ok": False,
            "error": (
                "Uninstall is blocked because no interactive confirmation is available. "
                "Nothing was changed."
            ),
        }
    if not ctx.confirm_uninstall(plan):
        return {
            "ok": False,
            "cancelled": True,
            "error": "The user cancelled the uninstall. Nothing was changed.",
        }

    result = apps.run_uninstall(app)
    if result.get("ok"):
        ctx.emit("delete", f"Uninstalled {app.name} via its own uninstaller")
    return result


def result_for_model(result: dict) -> str:
    text = json.dumps(result, ensure_ascii=False, default=str)
    if len(text) > MAX_RESULT_CHARS:
        text = text[:MAX_RESULT_CHARS] + " …(truncated)"
    return text


def _short(result: dict) -> str:
    if result.get("ok"):
        if "uninstalled" in result:
            return f"ok — uninstalled {result['uninstalled']}"
        if "deleted" in result:
            return f"ok — {len(result['deleted'])} item(s) removed"
        if "opened" in result:
            return f"ok — {result['opened']}"
        if "launched" in result:
            return f"ok — {result['launched']}"
        if "results" in result:
            return f"ok — {len(result['results'])} results"
        if "matches" in result:
            return f"ok — {result['count']} matches"
        if "items" in result:
            return f"ok — {result['count']} entries"
        if "exit_code" in result:
            return f"ok — exit {result['exit_code']}"
        if "url" in result and "path" in result:
            return f"ok — downloaded {result.get('size', '')} to {result['path']}"
        if "content" in result:
            return f"ok — read {len(result['content'])} chars from {result['path']}"
        if "path" in result and "bytes" in result:
            return f"ok — wrote {result['path']}"
        return "ok"
    return "failed — " + str(result.get("error", ""))[:160]
