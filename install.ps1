# Ember — reproducible setup.
# Run from this folder:  powershell -ExecutionPolicy Bypass -File .\install.ps1
# Safe to re-run: every step checks what already exists.
param(
    [string]$Model = "",           # catalog id to fetch, e.g. qwen2.5-7b-q4km
    [switch]$SkipLlama,
    [switch]$SkipModels
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$LlamaTag = "b13398"
$LlamaZip = "llama-$LlamaTag-bin-win-cuda-12.4-x64.zip"
$CudartZip = "cudart-llama-bin-win-cuda-12.4-x64.zip"
$LlamaBase = "https://github.com/ggml-org/llama.cpp/releases/download/$LlamaTag"

function Write-Step($text) { Write-Host "`n== $text" -ForegroundColor Cyan }

# ---------------------------------------------------------------- python
Write-Step "Python environment"
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    python -m venv .venv
}
& ".venv\Scripts\python.exe" -m pip install --upgrade pip -q
& ".venv\Scripts\python.exe" -m pip install -r requirements.txt -q
Write-Host "Python packages installed."

# --------------------------------------------------------------- runtime
if (-not $SkipLlama) {
    Write-Step "llama.cpp CUDA runtime (Pascal-safe: -fa off is set by the app)"
    New-Item -ItemType Directory -Force -Path "runtime","runtime\llama" | Out-Null
    if (-not (Test-Path "runtime\llama\llama-server.exe")) {
        $zip = "runtime\llama-cuda.zip"
        if (-not (Test-Path $zip)) {
            curl.exe -L --fail --retry 3 -o $zip "$LlamaBase/$LlamaZip"
        }
        Expand-Archive -Path $zip -DestinationPath "runtime\llama" -Force
    }
    if (-not (Test-Path "runtime\llama\cudart64_12.dll")) {
        $zip = "runtime\cudart.zip"
        if (-not (Test-Path $zip)) {
            curl.exe -L --fail --retry 3 -o $zip "$LlamaBase/$CudartZip"
        }
        Expand-Archive -Path $zip -DestinationPath "runtime\llama" -Force
    }
    if (Test-Path "runtime\llama\llama-server.exe") {
        Write-Host "llama-server.exe ready."
    } else {
        Write-Warning "llama-server.exe not found after extraction; model loading will use Ollama only."
    }
}

# ---------------------------------------------------------------- models
if (-not $SkipModels) {
    Write-Step "Local models"
    & ".venv\Scripts\python.exe" -c @"
import sys
sys.path.insert(0, r'$Root')
from app.llm import catalog
from app.paths import MODELS_DIR
from app.llm.downloader import download_file

picked = [m for m in catalog.CATALOG if (m.id == r'$Model' if r'$Model' else m.id == 'qwen2.5-7b-q4km')]
for m in picked:
    dest = MODELS_DIR / m.filename
    if not dest.exists():
        print(f'downloading {m.filename} ({m.size_gb} GB)...')
        download_file(m.url, dest, progress=lambda d, t: None)
    if m.mmproj_file:
        mm = MODELS_DIR / m.mmproj_file
        if not mm.exists():
            download_file(m.mmproj_url, mm, progress=lambda d, t: None)
    print(f'ready: {dest}')
"@
}

# -------------------------------------------------------------- shortcut
Write-Step "Desktop shortcut"
$desktop = [Environment]::GetFolderPath("Desktop")
$lnk = Join-Path $desktop "Ember.lnk"
$sh = New-Object -ComObject WScript.Shell
$sc = $sh.CreateShortcut($lnk)
$sc.TargetPath = "$env:WINDIR\System32\wscript.exe"
$sc.Arguments = "`"$Root\Ember.vbs`""
$sc.WorkingDirectory = $Root
$sc.IconLocation = "$Root\ember.ico"
$sc.Description = "Ember - local desktop assistant"
$sc.Save()
Write-Host "Shortcut written to $lnk"

Write-Host "`nDone. Double-click Ember.vbs or the desktop shortcut." -ForegroundColor Green
