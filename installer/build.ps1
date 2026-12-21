param([switch]$BackendOnly,[switch]$ReuseBackend)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location "$root\backend"
try {
    if (!$ReuseBackend) {
        $python = ".\.venv312\Scripts\python.exe"
        if (!(Test-Path $python)) { $python = ".\.venv\Scripts\python.exe" }
        & $python -m PyInstaller --noconfirm --windowed --onedir --name windows-skydive --noupx --icon "$PSScriptRoot\skydive.ico" --version-file "$PSScriptRoot\version.txt" `
            --hidden-import app.main --hidden-import uvicorn.protocols.http.h11_impl `
            --hidden-import uvicorn.protocols.websockets.websockets_sansio_impl --hidden-import uvicorn.lifespan.on `
            --hidden-import uvicorn.loops.asyncio --hidden-import pynput.keyboard._win32 `
            --hidden-import pynput.mouse._win32 --hidden-import rapidfuzz `
            --hidden-import rapidfuzz.fuzz --hidden-import rapidfuzz.process `
            --hidden-import app.services.skydive_social_poster `
            --hidden-import app.services.skydive_alarms `
            --hidden-import app.services.skydive_smart_intent `
            --collect-data rapidocr_onnxruntime `
            --collect-binaries onnxruntime --collect-submodules rapidfuzz `
            --collect-submodules comtypes --exclude-module comtypes.test `
            --exclude-module pytest --exclude-module IPython launcher.py
        if ($LASTEXITCODE) { throw "Desktop build failed" }
    }
    if (!$BackendOnly) {
        Set-Location "$root\frontend"
        npm run build
        if ($LASTEXITCODE) { throw "UI build failed" }
        & "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" /Qp "$PSScriptRoot\windows-skydive.iss"
        if ($LASTEXITCODE) { throw "Installer build failed" }
    }
} finally { Pop-Location }
