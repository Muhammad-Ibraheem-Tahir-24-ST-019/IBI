#Requires -Version 5.1
<#
.SYNOPSIS
    Install IBI - Intelligent Personal Assistant on Windows 10/11.

.DESCRIPTION
    Creates a Python virtual environment (".venv" in the repository by default)
    and installs IBI into it. Nothing is installed into the system Python.

    By default the optional speech (faster-whisper + sounddevice), browser
    (Playwright) and docs (pypdf) extras are installed and the Chromium engine
    for Playwright is downloaded. Use -Minimal to install the zero-dependency
    core only.

.PARAMETER Minimal
    Install only the core package (no speech, browser or PDF extras).

.PARAMETER VenvDir
    Directory for the virtual environment. Defaults to "<repo>\.venv".

.PARAMETER DryRun
    Print the commands that would run and exit without changing anything.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\install_windows.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\install_windows.ps1 -Minimal
#>
param(
    [switch]$Minimal,
    [string]$VenvDir = "",
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
if (-not $VenvDir) { $VenvDir = Join-Path $RepoRoot ".venv" }

function Invoke-Checked {
    param([string]$Exe, [string[]]$Arguments)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed (exit code $LASTEXITCODE): $Exe $($Arguments -join ' ')"
    }
}

# ------------------------------------------------------------------ Python 3.10+
$candidates = @(
    @{ Exe = "py"; Args = @("-3.12") },
    @{ Exe = "py"; Args = @("-3.11") },
    @{ Exe = "py"; Args = @("-3.10") },
    @{ Exe = "py"; Args = @("-3") },
    @{ Exe = "python"; Args = @() }
)
$Python = $null
foreach ($candidate in $candidates) {
    if (-not (Get-Command $candidate.Exe -ErrorAction SilentlyContinue)) { continue }
    & $candidate.Exe @($candidate.Args + @("-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)")) 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) { $Python = $candidate; break }
}
if (-not $Python) {
    Write-Host "error: Python 3.10 or newer was not found." -ForegroundColor Red
    Write-Host "       Install it from https://www.python.org/downloads/windows/ (tick 'Add python.exe to PATH')"
    Write-Host "       or with winget:  winget install Python.Python.3.12"
    exit 1
}
$version = & $Python.Exe @($Python.Args + @("--version")) 2>&1
Write-Host "==> Using $version"

$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
if ($Minimal) {
    $PipTarget = $RepoRoot
    $ExtraName = "core only (-Minimal)"
} else {
    $PipTarget = "$RepoRoot[speech,browser,docs]"
    $ExtraName = "core + speech, browser and docs extras"
}

Write-Host "==> Virtual environment: $VenvDir"
if ($DryRun) {
    Write-Host "    `"$($Python.Exe)`" $($Python.Args -join ' ') -m venv `"$VenvDir`""
    Write-Host "    `"$VenvPython`" -m pip install --upgrade pip"
    Write-Host "    `"$VenvPython`" -m pip install -e `"$PipTarget`""
    if (-not $Minimal) {
        Write-Host "    `"$VenvPython`" -m playwright install chromium"
    }
    Write-Host ""
    Write-Host "Dry run: nothing was installed."
    exit 0
}

if (-not (Test-Path $VenvPython)) {
    Invoke-Checked -Exe $Python.Exe -Arguments @($Python.Args + @("-m", "venv", $VenvDir))
} else {
    Write-Host "    (already exists, reusing it)"
}

Write-Host "==> Installing IBI ($ExtraName)"
Write-Host "    $PipTarget"
Invoke-Checked -Exe $VenvPython -Arguments @("-m", "pip", "install", "--upgrade", "pip")
Invoke-Checked -Exe $VenvPython -Arguments @("-m", "pip", "install", "-e", $PipTarget)

if (-not $Minimal) {
    Write-Host "==> Installing the Playwright Chromium engine (about 150 MB; skip with -Minimal)"
    & $VenvPython -m playwright install chromium
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "The Playwright browser download failed. Browser automation stays disabled until you run:"
        Write-Warning "  `"$VenvPython`" -m playwright install chromium"
    }
}

# ------------------------------------------------------------------- Ollama hint
if (Get-Command ollama -ErrorAction SilentlyContinue) {
    Write-Host "==> Ollama found. Default model (about 1 GB):  ollama pull qwen2.5:1.5b"
} else {
    Write-Host "==> Ollama was not found. IBI still runs deterministic commands, document search and the UI;"
    Write-Host "    local LLM answers need Ollama: https://ollama.com/download/windows"
    Write-Host "    Then pull the default model:  ollama pull qwen2.5:1.5b"
}

Write-Host ""
Write-Host "Next steps:"
Write-Host "  & `"$VenvDir\Scripts\Activate.ps1`"    # or call `"$VenvDir\Scripts\ibi.exe`" directly"
Write-Host "  ibi doctor                          # checks Python, Ollama, speech, browser and workspace"
Write-Host "  ibi serve                           # opens the web UI on http://127.0.0.1:8765/"
