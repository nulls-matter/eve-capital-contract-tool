$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path "$PSScriptRoot\.venv\Scripts\python.exe")) {
    Write-Error "Virtual environment not found. Create it with: python -m venv .venv && .\.venv\Scripts\pip install -r requirements.txt"
}
& "$PSScriptRoot\.venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000
