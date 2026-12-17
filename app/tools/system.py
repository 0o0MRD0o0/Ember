"""App launching, URL opening, search, weather and file downloads."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
import urllib.parse
import webbrowser
from datetime import datetime
from pathlib import Path

import requests

from ..config import CONFIG
from ..logging_setup import get_logger
from ..paths import human_size
from . import safety

log = get_logger("system")

DETACHED = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP

APP_ALIASES: dict[str, list[str]] = {
    "notepad": ["notepad.exe"],
    "calculator": ["calc.exe"],
    "calc": ["calc.exe"],
    "paint": ["mspaint.exe"],
    "explorer": ["explorer.exe"],
    "file explorer": ["explorer.exe"],
    "files": ["explorer.exe"],
    "cmd": ["cmd.exe"],
    "command prompt": ["cmd.exe"],
    "powershell": ["powershell.exe"],
    "terminal": ["wt.exe", "powershell.exe"],
    "task manager": ["taskmgr.exe"],
    "control panel": ["control.exe"],
    "settings": ["ms-settings:"],
    "snipping tool": ["SnippingTool.exe"],
    "vs code": ["code.cmd", "code.exe"],
    "vscode": ["code.cmd", "code.exe"],
    "chrome": ["chrome.exe"],
    "google chrome": ["chrome.exe"],
    "firefox": ["firefox.exe"],
    "edge": ["msedge.exe"],
    "microsoft edge": ["msedge.exe"],
    "spotify": ["Spotify.exe"],
    "discord": ["Discord.exe"],
    "steam": ["steam.exe"],
    "word": ["WINWORD.EXE"],
    "excel": ["EXCEL.EXE"],
    "outlook": ["OUTLOOK.EXE"],
    "wordpad": ["write.exe"],
}

SEARCH_DIRS = [
    os.environ.get("LOCALAPPDATA", ""),
    os.environ.get("ProgramFiles", ""),
    os.environ.get("ProgramFiles(x86)", ""),
    r"C:\Program Files\WindowsApps",
]


def _locate(exe: str) -> str | None:
    if exe.startswith("ms-"):
        return exe
    found = shutil.which(exe)
    if found:
        return found
    name = exe.lower()
    for base in SEARCH_DIRS:
        if not base or not os.path.isdir(base):
            continue
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if not d.startswith(".")][:40]
            for f in files:
                if f.lower() == name:
                    return os.path.join(root, f)
            if root.count(os.sep) - base.count(os.sep) > 3:
                dirs[:] = []
    return None


def open_app(name: str) -> dict:
    key = (name or "").strip().lower()
    if not key:
        return {"ok": False, "error": "No application name given."}

    candidates = APP_ALIASES.get(key, [name])
    for exe in candidates:
        if exe.startswith("ms-"):
            try:
                os.startfile(exe)  # type: ignore[attr-defined]
                return {"ok": True, "launched": exe}
            except OSError as exc:
                return {"ok": False, "error": str(exc)}
        path = _locate(exe)
        if path:
            try:
                subprocess.Popen(
                    [path],
                    creationflags=DETACHED,
                    close_fds=True,
                    cwd=os.path.dirname(path) or None,
                )
                return {"ok": True, "launched": path}
            except Exception as exc:  # noqa: BLE001
                log.warning("launch failed for %s: %s", path, exc)
                continue

    return {
        "ok": False,
        "error": f"Could not find an app matching '{name}'. Known: {', '.join(sorted(APP_ALIASES))}.",
    }


def open_url(url: str) -> dict:
    raw = (url or "").strip()
    if not raw:
        return {"ok": False, "error": "No URL given."}
    if not raw.lower().startswith(("http://", "https://")):
        raw = "https://" + raw
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return {"ok": False, "error": f"Not a valid web address: {url}"}
    ok = webbrowser.open(raw, new=2)
    return {"ok": bool(ok), "opened": raw, "error": "" if ok else "The browser refused to open."}


def open_path(raw_path: str) -> dict:
    p = safety.resolve(raw_path)
    if not p.exists():
        return {"ok": False, "error": f"Not found: {p}"}
    try:
        os.startfile(str(p))  # type: ignore[attr-defined]
        return {"ok": True, "opened": str(p)}
    except OSError as exc:
        return {"ok": False, "error": f"Windows could not open it: {exc}"}


_BAD_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _safe_filename(name: str) -> str:
    clean = _BAD_FILENAME.sub("_", (name or "").strip()).strip(" .")
    if clean in ("", ".", ".."):
        return ""
    return clean[:150]


def _filename_from_url(parsed: urllib.parse.ParseResult) -> str:
    tail = parsed.path.rstrip("/").rsplit("/", 1)[-1]
    return _safe_filename(urllib.parse.unquote(tail))


def _filename_from_header(value: str) -> str:
    if not value:
        return ""
    star = re.search(r"filename\*=(?:UTF-8'')?([^;]+)", value, re.IGNORECASE)
    if star:
        return _safe_filename(urllib.parse.unquote(star.group(1).strip().strip('"')))
    plain = re.search(r'filename="?([^";]+)"?', value, re.IGNORECASE)
    return _safe_filename(plain.group(1).strip()) if plain else ""


def _unique_path(path: Path) -> Path:
    stem, suffix = path.stem, path.suffix
    for i in range(1, 1000):
        candidate = path.with_name(f"{stem} ({i}){suffix}")
        if not candidate.exists():
            return candidate
    return path.with_name(f"{stem} ({int(time.time())}){suffix}")


def download_file(url: str, destination: str = "", overwrite: bool = False) -> dict:
    """Download an http/https file. Default folder: the user's Downloads.

    Streams into a .part file and renames on success, so an interrupted transfer
    never leaves a truncated file under the final name. Existing files are kept
    and the new copy gets a number unless overwrite is true.
    """
    raw = (url or "").strip()
    if not raw:
        return {"ok": False, "error": "No URL given."}
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return {"ok": False, "error": f"Not a valid http/https URL: {url}"}

    dest_dir: Path | None = None
    dest_file: Path | None = None
    dest_text = (destination or "").strip()
    if dest_text:
        target = safety.resolve(dest_text)
        if target.exists() and target.is_dir():
            dest_dir = target
        elif dest_text.endswith(("/", "\\")):
            dest_dir = target
        else:
            dest_file = target
    else:
        dest_dir = Path.home() / "Downloads"

    fallback_name = _filename_from_url(parsed) or "download.bin"
    try:
        with requests.get(
            raw,
            stream=True,
            timeout=(15, 60),
            headers={"User-Agent": BROWSER_UA},
            allow_redirects=True,
        ) as response:
            response.raise_for_status()
            final_parsed = urllib.parse.urlparse(response.url or raw)
            header_name = _filename_from_header(response.headers.get("Content-Disposition", ""))
            name = header_name or fallback_name or _filename_from_url(final_parsed) or "download.bin"

            if dest_file is not None:
                target_path = dest_file
            else:
                target_path = (dest_dir or (Path.home() / "Downloads")) / _safe_filename(name)
            if target_path.exists() and not overwrite:
                target_path = _unique_path(target_path)

            target_path.parent.mkdir(parents=True, exist_ok=True)
            temp_path = target_path.with_name(target_path.name + ".part")
            total = 0
            try:
                with open(temp_path, "wb") as fh:
                    for chunk in response.iter_content(chunk_size=256 * 1024):
                        if not chunk:
                            continue
                        fh.write(chunk)
                        total += len(chunk)
                temp_path.replace(target_path)
            except Exception:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
    except requests.RequestException as exc:
        return {"ok": False, "error": f"Download failed: {exc}"}
    except OSError as exc:
        return {"ok": False, "error": f"Could not save the file: {exc}"}

    log.info("downloaded %d bytes from %s to %s", total, raw[:200], target_path)
    return {
        "ok": True,
        "path": str(target_path),
        "bytes": total,
        "size": human_size(total),
        "url": response.url or raw,
    }


BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


def web_search(query: str, limit: int = 5) -> dict:
    """Bing's HTML endpoint, parsed. DuckDuckGo now answers scrapers with a challenge page."""
    q = (query or "").strip()
    if not q:
        return {"ok": False, "error": "Empty search query."}
    try:
        r = requests.get(
            "https://www.bing.com/search",
            params={"q": q, "setlang": "en"},
            headers={"User-Agent": BROWSER_UA, "Accept-Language": "en-US,en;q=0.9"},
            timeout=15,
        )
        r.raise_for_status()
    except requests.RequestException as exc:
        return {"ok": False, "error": f"Search failed: {exc}"}

    from bs4 import BeautifulSoup

    soup = BeautifulSoup(r.text, "html.parser")
    results = []
    for block in soup.select("li.b_algo"):
        link = block.select_one("h2 a")
        if not link:
            continue
        href = _unwrap_bing(link.get("href", ""))
        if not href.startswith("http"):
            continue
        snippet_el = block.select_one("p")
        results.append(
            {
                "title": link.get_text(" ", strip=True),
                "url": href,
                "snippet": snippet_el.get_text(" ", strip=True) if snippet_el else "",
            }
        )
        if len(results) >= limit:
            break

    if not results:
        return {"ok": False, "error": "No results parsed. The search page layout may have changed."}
    return {"ok": True, "query": q, "results": results}


def _unwrap_bing(href: str) -> str:
    """Bing wraps outbound links in bing.com/ck/a?...&u=a1<base64url>."""
    if "bing.com/ck/a" not in href:
        return href
    import base64

    query = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
    raw = (query.get("u") or [""])[0]
    if raw.startswith("a1"):
        body = raw[2:]
        body += "=" * (-len(body) % 4)
        try:
            return base64.urlsafe_b64decode(body).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            return href
    return href


def get_weather(location: str) -> dict:
    place = (location or "").strip() or "auto"
    try:
        if place.lower() in ("auto", "here", "current location", "me"):
            loc = _locate_by_ip()
        else:
            loc = _geocode(place)
        if not loc:
            return {"ok": False, "error": f"Could not find a place named '{location}'."}

        imperial = str(CONFIG.get("weather_units", "metric")).lower() == "imperial"
        params = {
            "latitude": loc["lat"],
            "longitude": loc["lon"],
            "current": "temperature_2m,relative_humidity_2m,apparent_temperature,"
                       "precipitation,weather_code,wind_speed_10m",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "timezone": "auto",
            "forecast_days": 3,
        }
        if imperial:
            params |= {
                "temperature_unit": "fahrenheit",
                "wind_speed_unit": "mph",
                "precipitation_unit": "inch",
            }
        r = requests.get("https://api.open-meteo.com/v1/forecast", params=params, timeout=15)
        r.raise_for_status()
        data = r.json()
    except requests.RequestException as exc:
        return {"ok": False, "error": f"Weather lookup failed: {exc}"}

    cur = data.get("current", {})
    daily = data.get("daily", {})
    days = []
    for i, date in enumerate(daily.get("time", [])[:3]):
        days.append(
            {
                "date": date,
                "condition": _wmo(daily.get("weather_code", [0] * 3)[i]),
                "high": daily.get("temperature_2m_max", [None] * 3)[i],
                "low": daily.get("temperature_2m_min", [None] * 3)[i],
                "rain_chance": daily.get("precipitation_probability_max", [None] * 3)[i],
            }
        )

    return {
        "ok": True,
        "place": f"{loc['name']}, {loc.get('country', '')}".strip(", "),
        "units": {"temperature": "°F" if imperial else "°C", "wind": "mph" if imperial else "km/h"},
        "now": {
            "condition": _wmo(cur.get("weather_code", 0)),
            "temp": cur.get("temperature_2m"),
            "feels": cur.get("apparent_temperature"),
            "humidity": cur.get("relative_humidity_2m"),
            "wind": cur.get("wind_speed_10m"),
        },
        "forecast": days,
    }


def _geocode(place: str) -> dict | None:
    try:
        r = requests.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": place, "count": 1, "language": "en", "format": "json"},
            timeout=12,
        )
        r.raise_for_status()
        rows = r.json().get("results") or []
        if not rows:
            return None
        row = rows[0]
        return {
            "name": row.get("name", place),
            "country": row.get("country", ""),
            "lat": row["latitude"],
            "lon": row["longitude"],
        }
    except Exception:  # noqa: BLE001
        return None


def _locate_by_ip() -> dict | None:
    """Three free geolocation services, first one that answers wins."""
    try:
        r = requests.get("http://ip-api.com/json/", timeout=8)
        j = r.json()
        if j.get("status") == "success" and j.get("lat") is not None:
            return {
                "name": j.get("city") or "your area",
                "country": j.get("country", ""),
                "lat": j["lat"],
                "lon": j["lon"],
            }
    except Exception:  # noqa: BLE001
        pass

    try:
        r = requests.get("https://ipinfo.io/json", timeout=8)
        j = r.json()
        loc = (j.get("loc") or "").split(",")
        if len(loc) == 2:
            return {
                "name": j.get("city") or "your area",
                "country": j.get("country", ""),
                "lat": float(loc[0]),
                "lon": float(loc[1]),
            }
    except Exception:  # noqa: BLE001
        pass

    try:
        r = requests.get("https://ipapi.co/json/", timeout=8)
        j = r.json()
        if j.get("latitude") is not None:
            return {
                "name": j.get("city") or "your area",
                "country": j.get("country_name", ""),
                "lat": j["latitude"],
                "lon": j["longitude"],
            }
    except Exception:  # noqa: BLE001
        pass
    return None


def _wmo(code: int) -> str:
    table = {
        0: "clear sky", 1: "mostly clear", 2: "partly cloudy", 3: "overcast",
        45: "fog", 48: "freezing fog", 51: "light drizzle", 53: "drizzle",
        55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
        71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains",
        80: "rain showers", 81: "showers", 82: "violent showers",
        85: "snow showers", 86: "heavy snow showers", 95: "thunderstorm",
        96: "thunderstorm with hail", 99: "severe thunderstorm with hail",
    }
    return table.get(int(code or 0), "unknown")


def get_time() -> dict:
    now = datetime.now().astimezone()
    return {
        "ok": True,
        "local_time": now.strftime("%A, %d %B %Y, %H:%M:%S"),
        "timezone": now.tzname(),
    }


def system_status() -> dict:
    import psutil

    vm = psutil.virtual_memory()
    out = {
        "ok": True,
        "cpu_percent": psutil.cpu_percent(interval=0.4),
        "ram_used_gb": round(vm.used / 1024 ** 3, 1),
        "ram_total_gb": round(vm.total / 1024 ** 3, 1),
        "disk_free_gb": round(psutil.disk_usage("C:/").free / 1024 ** 3, 1),
    }
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,memory.used,utilization.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=6, creationflags=0x08000000,
        )
        line = r.stdout.strip().splitlines()[0]
        name, total, used, util = [x.strip() for x in line.split(",")]
        out["gpu"] = {
            "name": name,
            "vram_total_mb": int(total),
            "vram_used_mb": int(used),
            "util_percent": int(util),
        }
    except Exception:  # noqa: BLE001
        out["gpu"] = None
    return out
