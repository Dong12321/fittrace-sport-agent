$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$environmentRoot = Join-Path $projectRoot '.venv'
$pythonPath = Join-Path $environmentRoot 'Scripts\python.exe'

if (-not (Test-Path -LiteralPath $pythonPath)) {
    $pythonReady = $false
    foreach ($version in @('3.12', '3.11', '3.10')) {
        & py "-$version" -c 'import sys; print(sys.version)' 2>$null
        if ($LASTEXITCODE -eq 0) {
            & py "-$version" -m venv $environmentRoot
            if ($LASTEXITCODE -ne 0) { throw 'Could not create Python environment.' }
            $pythonReady = $true
            break
        }
    }
    if (-not $pythonReady) { throw 'Install Python 3.10 or newer with the Python launcher first.' }
}

$env:PYTHONUTF8 = '1'
& $pythonPath -m pip install -r (Join-Path $projectRoot 'requirements-windows.lock.txt')
if ($LASTEXITCODE -ne 0) { throw 'Python dependency installation failed.' }
Push-Location (Join-Path $projectRoot 'src\frontend')
try {
    if (Test-Path -LiteralPath 'package-lock.json') { & npm.cmd ci } else { & npm.cmd install }
    if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed.' }
    & npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
} finally { Pop-Location }
Write-Host 'Setup complete. Run workflows\scripts\start.ps1.'
