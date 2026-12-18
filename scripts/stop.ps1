param([int]$Port = 8000)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path $PSScriptRoot -Parent
$pythonPath = [IO.Path]::GetFullPath((Join-Path $projectRoot '.venv\Scripts\python.exe'))
$listeners = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
if (-not $listeners.Count) { Write-Host "No service is listening on port $Port."; exit 0 }
foreach ($listener in $listeners) {
    $serviceProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $($listener.OwningProcess)"
    $parentProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $($serviceProcess.ParentProcessId)"
    if ($listener.LocalAddress -ne '127.0.0.1' -or
        $serviceProcess.CommandLine -notlike '*uvicorn app.main:app --app-dir backend*' -or
        $parentProcess.ExecutablePath -ne $pythonPath -or
        $parentProcess.CommandLine -notlike '*uvicorn app.main:app --app-dir backend*') {
        throw "Port $Port is not owned by this project's verified local Python service. No process was stopped."
    }
    Stop-Process -Id $serviceProcess.ProcessId -ErrorAction Stop
}
Write-Host 'Sport Agent stopped. Saved data is unchanged.'
