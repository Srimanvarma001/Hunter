# Hunter - one-click run script (Windows PowerShell 5.1)
# Usage: powershell -ExecutionPolicy Bypass -File run.ps1
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

Write-Host "== Hunter setup =="

# 1. Python check
try { & python --version } catch { Write-Host "ERROR: python not found in PATH. Install Python 3.11+ first."; exit 1 }

# 2. Venv
if (-not (Test-Path -LiteralPath ".\.venv\Scripts\python.exe")) {
  Write-Host "-- creating .venv --"
  & python -m venv .venv
}
$Py = ".\.venv\Scripts\python.exe"
& $Py --version

# 3. Deps
Write-Host "-- installing requirements --"
& $Py -m pip install --upgrade pip
& $Py -m pip install -r requirements.txt

# 4. Chromium (needed for Apply pipeline; skip with -SkipBrowser)
if ($args -notcontains "-SkipBrowser") {
  Write-Host "-- ensuring playwright chromium --"
  & $Py -m playwright install chromium
}

# 5. .env
if (-not (Test-Path -LiteralPath ".\.env")) {
  Write-Host "-- creating .env from .env.example --"
  Copy-Item -LiteralPath ".\.env.example" -Destination ".\.env"
  Write-Host "EDIT .env now and set DEEPSEEK_API_KEY=sk-... then re-run."
  notepad.exe ".\.env"
  exit 0
}
$envContent = Get-Content -LiteralPath ".\.env" -Raw
if ($envContent -notmatch "DEEPSEEK_API_KEY\s*=\s*sk-\S+") {
  Write-Host "WARNING: DEEPSEEK_API_KEY not set in .env. Discovery will work, but CV parse / matching reasoning / cover letters will return 500."
}

# 6. Tests (skip with -SkipTests)
if ($args -notcontains "-SkipTests") {
  Write-Host "-- running tests --"
  & $Py -m pytest -q
  if (-not $?) { Write-Host "Tests failed. Fix before running."; exit 1 }
}

# 7. Run server
Write-Host "-- starting server at http://127.0.0.1:8000 --"
Start-Process "http://127.0.0.1:8000"
& $Py -m uvicorn main:app --reload --host 127.0.0.1 --port 8000
