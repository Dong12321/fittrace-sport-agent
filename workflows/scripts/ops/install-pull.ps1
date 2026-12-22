param(
    [Parameter(Mandatory=$true)][string]$Server,
    [Parameter(Mandatory=$true)][string]$KeyPath
)
$ErrorActionPreference = 'Stop'
if ($Server -notmatch '^[A-Za-z0-9.-]+$') { throw 'Invalid server' }
$project = (Get-Item -LiteralPath $PSScriptRoot).Parent.Parent.Parent.FullName
$python = Join-Path $project '.venv\Scripts\pythonw.exe'
$script = Join-Path $PSScriptRoot 'offsite.py'
$folder = Join-Path $project 'runtime\cloud-backups\encrypted'
$key = (Get-Item -LiteralPath $KeyPath).FullName
foreach ($file in @($python,$script,(Join-Path $folder 'identity.dpapi'),(Join-Path $folder 'last-success.txt'))) {
    if (!(Test-Path -LiteralPath $file -PathType Leaf)) { throw "Missing $file" }
}
$owner = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$arguments = "-I -B `"$script`" pull --folder `"$folder`" --host $Server --ssh-key `"$key`""
$action = New-ScheduledTaskAction -Execute $python -Argument $arguments -WorkingDirectory $project
$triggers = @((New-ScheduledTaskTrigger -AtLogOn -User $owner),(New-ScheduledTaskTrigger -Daily -At '04:00'))
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 20) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 15)
$principal = New-ScheduledTaskPrincipal -UserId $owner -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName 'FitTrace-Encrypted-Pull' -Action $action -Trigger $triggers -Principal $principal -Settings $settings -Description 'Pull and verify encrypted FitTrace snapshots after login and daily. No saved password.'
