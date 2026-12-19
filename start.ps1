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
if (Test-Path (Join-Path $BackendDir ".venv312\Scripts\python.exe")) {
    $VenvPy = Join-Path $BackendDir ".venv312\Scripts\python.exe"
}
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

function Get-SkydiveFreePort([int]$PreferredPort) {
    foreach ($port in @($PreferredPort, 0)) {
        $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $port)
        try {
            $listener.Start()
            return $listener.LocalEndpoint.Port
        } catch [System.Net.Sockets.SocketException] {
            if ($port -eq 0) { throw }
        } finally { $listener.Stop() }
    }
}
$ApiPort = Get-SkydiveFreePort 8000
$UiPort = Get-SkydiveFreePort 5173
$PreviousPort = $env:SKYDIVE_API_PORT
$env:SKYDIVE_API_PORT = "$ApiPort"
$BackendJob = Start-Process -WindowStyle Hidden -FilePath $VenvPy `
    -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "$ApiPort" `
    -WorkingDirectory $BackendDir `
    -PassThru

Write-Host "[Started] FastAPI Backend (PID $($BackendJob.Id)) -> http://127.0.0.1:$ApiPort" -ForegroundColor Cyan

try {
    Push-Location $FrontendDir
    Write-Host "[Started] Frontend Cockpit -> http://127.0.0.1:$UiPort (Ctrl+C to stop)" -ForegroundColor Green
    npm run dev -- --host 127.0.0.1 --port $UiPort --strictPort
} finally {
    Pop-Location
    $env:SKYDIVE_API_PORT = $PreviousPort
    if ($BackendJob -and -not $BackendJob.HasExited) {
        Stop-Process -Id $BackendJob.Id -Force -ErrorAction SilentlyContinue
    }
}
