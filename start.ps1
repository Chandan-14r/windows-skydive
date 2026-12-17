$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$BackendDir = Join-Path $Root "backend"
$FrontendDir = Join-Path $Root "frontend"

Write-Host ""
Write-Host "=== Windows Skydive (Standalone Open-Source Edition) ===" -ForegroundColor Green

if (-not (Test-Path (Join-Path $Root ".env"))) {
    Copy-Item (Join-Path $Root ".env.example") (Join-Path $Root ".env")
    Write-Host "[Init] Created .env from .env.example — you can enter GEMINI_API_KEY inside the UI Setup modal." -ForegroundColor Yellow
}

$VenvPy = Join-Path $BackendDir ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    Write-Host "[Backend] Creating Python .venv and installing dependencies..." -ForegroundColor Cyan
    Push-Location $BackendDir
    python -m venv .venv
    & $VenvPy -m pip install -r requirements.txt
    Pop-Location
}

if (-not (Test-Path (Join-Path $FrontendDir "node_modules"))) {
    Write-Host "[Frontend] Installing npm dependencies..." -ForegroundColor Cyan
    Push-Location $FrontendDir
    npm install
    Pop-Location
}

$BackendJob = Start-Process -FilePath $VenvPy `
    -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000" `
    -WorkingDirectory $BackendDir `
    -PassThru

Write-Host "[Started] FastAPI Backend (PID $($BackendJob.Id)) -> http://127.0.0.1:8000" -ForegroundColor Cyan

try {
    Set-Location $FrontendDir
    Write-Host "[Started] Frontend Cockpit -> http://127.0.0.1:5173 (Ctrl+C to stop)" -ForegroundColor Green
    npm run dev -- --host 127.0.0.1 --port 5173
} finally {
    if ($BackendJob -and -not $BackendJob.HasExited) {
        Stop-Process -Id $BackendJob.Id -Force -ErrorAction SilentlyContinue
    }
}
