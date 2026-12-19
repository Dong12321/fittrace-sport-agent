<#!
.SYNOPSIS
Starts the local app and maintains an SSH reverse tunnel to a reverse proxy.

.DESCRIPTION
The application and its database stay on this PC. The remote server only sees
an SSH endpoint on 127.0.0.1 and an Nginx instance can proxy to that endpoint.
#>
param(
    [Parameter(Mandatory)]
    [string]$RemoteHost,

    [Parameter(Mandatory)]
    [string]$PublicOrigin,

    [string]$RemoteUser = 'Administrator',
    [int]$RemoteSshPort = 22,
    [int]$RemoteTunnelPort = 18000,
    [int]$LocalAppPort = 8000,
    [string]$KeyPath = (Join-Path $env:USERPROFILE '.ssh\courtwise_tunnel')
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$sshPath = Join-Path $env:WINDIR 'System32\OpenSSH\ssh.exe'

$runtimeDir = Join-Path $projectRoot 'runtime'
New-Item -ItemType Directory -Path $runtimeDir -Force | Out-Null
$lockPath = Join-Path $runtimeDir ("reverse-share-{0}.lock" -f $LocalAppPort)
try {
    $shareLock = [IO.File]::Open($lockPath, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
} catch [IO.IOException] {
    if (($_.Exception.GetBaseException().HResult -band 0xFFFF) -notin @(32,33)) { throw }
    Write-Host "对外访问已在运行，没有重复启动或重启后端。入口：$PublicOrigin"
    return
}

try {
    if (-not (Test-Path -LiteralPath $sshPath)) { throw '未找到 Windows OpenSSH 客户端。请在“可选功能”中安装 OpenSSH Client。' }
    if (-not (Test-Path -LiteralPath $KeyPath -PathType Leaf)) { throw "找不到私钥：$KeyPath。请选择不带 .pub 后缀的私钥文件。" }
    try {
        $uri = [System.Uri]$PublicOrigin
    } catch {
        throw 'PublicOrigin 必须是完整地址，例如 http://101.201.105.223。'
    }
    if ($uri.Scheme -notin @('http', 'https') -or -not $uri.Host) { throw 'PublicOrigin 必须是完整的 http 或 https 地址。' }

    $probe = [System.Net.Sockets.TcpClient]::new()
    try {
        $connecting = $probe.BeginConnect($RemoteHost, $RemoteSshPort, $null, $null)
        if (-not $connecting.AsyncWaitHandle.WaitOne(5000, $false)) { throw "无法连接 $RemoteHost`:$RemoteSshPort。" }
        $probe.EndConnect($connecting)
    } finally {
        $probe.Dispose()
    }

    $startScript = Join-Path $PSScriptRoot 'start.ps1'
    $outLog = Join-Path $runtimeDir 'reverse-share-app-out.log'
    $errLog = Join-Path $runtimeDir 'reverse-share-app-err.log'
    $sshOutLog = Join-Path $runtimeDir 'reverse-share-ssh-out.log'
    $sshErrLog = Join-Path $runtimeDir 'reverse-share-ssh-err.log'

    if (Get-NetTCPConnection -LocalPort $LocalAppPort -State Listen -ErrorAction SilentlyContinue) {
        & (Join-Path $PSScriptRoot 'stop.ps1') -Port $LocalAppPort
    }

    Write-Host "启动本机服务：127.0.0.1:$LocalAppPort"
    $app = Start-Process -FilePath 'powershell.exe' -WindowStyle Hidden -PassThru `
        -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ('"' + $startScript + '"'), '-Port', $LocalAppPort, '-PublicOrigin', $PublicOrigin) `
        -RedirectStandardOutput $outLog -RedirectStandardError $errLog

    try {
        $ready = $false
        for ($second = 0; $second -lt 30; $second++) {
            Start-Sleep -Seconds 1
            $client = [System.Net.Sockets.TcpClient]::new()
            try {
                $connection = $client.BeginConnect('127.0.0.1', $LocalAppPort, $null, $null)
                $ready = $connection.AsyncWaitHandle.WaitOne(300, $false)
                if ($ready) { $client.EndConnect($connection); break }
            } finally {
                $client.Dispose()
            }
            if ($app.HasExited) { throw "本机服务启动失败。请查看 $errLog" }
        }
        if (-not $ready) { throw '本机服务在 30 秒内没有启动。' }

        Write-Host "本地数据仍保留在此电脑。外部入口：$PublicOrigin"
        Write-Host '正在建立反向隧道，首次连接需要几秒。保持此窗口开启；按 Ctrl+C 停止。'
        $sshArguments = @(
            '-N', '-T',
            '-i', $KeyPath,
            '-p', $RemoteSshPort,
            '-o', 'BatchMode=yes',
            '-o', 'ExitOnForwardFailure=yes',
            '-o', 'ServerAliveInterval=30',
            '-o', 'ServerAliveCountMax=3',
            '-R', "127.0.0.1:$RemoteTunnelPort`:127.0.0.1:$LocalAppPort",
            "$RemoteUser@$RemoteHost"
        )
        $sshStartArguments = @($sshArguments | ForEach-Object { '"' + ([string]$_).Replace('"', '\"') + '"' })
        while ($true) {
            $sshProcess = Start-Process -FilePath $sshPath -WindowStyle Hidden -PassThru `
                -ArgumentList $sshStartArguments -RedirectStandardOutput $sshOutLog -RedirectStandardError $sshErrLog
            while (-not $sshProcess.HasExited) {
                Start-Sleep -Seconds 1
                if ($app.HasExited) { throw "本机后端已停止，隧道随之退出。请重新运行对外访问.cmd；日志：$errLog" }
            }
            if ($app.HasExited) { throw "本机后端已停止，请重新运行对外访问.cmd；日志：$errLog" }
            Write-Warning "反向隧道已断开，将在 5 秒后重连。连接日志：$sshErrLog"
            Start-Sleep -Seconds 5
        }
    } finally {
        if ($sshProcess -and -not $sshProcess.HasExited) {
            Stop-Process -Id $sshProcess.Id -Force -ErrorAction SilentlyContinue
        }
        if ($app -and -not $app.HasExited) {
            & (Join-Path $PSScriptRoot 'stop.ps1') -Port $LocalAppPort
            Stop-Process -Id $app.Id -Force -ErrorAction SilentlyContinue
        }
    }
} finally {
    $shareLock.Dispose()
}
