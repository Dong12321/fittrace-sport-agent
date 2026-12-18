param(
    [int]$Port = 8000,
    [string]$PublicOrigin = ''
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path $PSScriptRoot -Parent
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) { throw 'Run scripts\setup.ps1 first.' }
if (-not (Test-Path -LiteralPath (Join-Path $projectRoot 'frontend\dist\index.html'))) { throw 'Frontend is not built. Run scripts\setup.ps1 first.' }
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) { throw "Port $Port is already in use. Select another port with -Port." }
$env:PYTHONPATH = "$projectRoot;$(Join-Path $projectRoot 'backend')"
$env:SPORT_AGENT_RUNTIME_DIR = Join-Path $projectRoot 'runtime'
$env:PYTHONUTF8 = '1'
if ($PublicOrigin) {
    try {
        $publicUri = [System.Uri]$PublicOrigin
    } catch {
        throw 'PublicOrigin 必须是完整地址，例如 http://101.201.105.223。'
    }
    if ($publicUri.Scheme -notin @('http', 'https') -or -not $publicUri.Host) {
        throw 'PublicOrigin 必须是完整的 http 或 https 地址。'
    }
    $env:SPORT_AGENT_WEB_ORIGIN = $PublicOrigin.TrimEnd('/')
    Write-Host "Sport Agent local service: http://127.0.0.1:$Port"
    Write-Host "Allowed reverse-proxy origin: $env:SPORT_AGENT_WEB_ORIGIN"
} else {
    Remove-Item Env:SPORT_AGENT_WEB_ORIGIN -ErrorAction SilentlyContinue
    Write-Host "Sport Agent: http://127.0.0.1:$Port (Ctrl+C stops the server)"
}
Push-Location $projectRoot
try {
    & $pythonPath -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port $Port
} finally { Pop-Location }
