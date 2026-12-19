<#!
.SYNOPSIS
Backs up SQLite databases from the Ubuntu ECS server and optionally syncs them to local runtime/.

.DESCRIPTION
1. Runs online SQLite backup (/opt/fittrace/scripts/backup_db.py) on the remote server
   (uses sqlite3.Connection.backup + PRAGMA integrity_check, safe while service is live).
2. Downloads state.sqlite3, knowledge-wiki.sqlite3, SHA256SUMS, and manifest.json to
   codex\runtime\cloud-backups\<timestamp>\.
3. Verifies SHA-256 hashes locally.
4. Optionally backs up existing local DBs and syncs the downloaded DBs into codex\runtime\.
#>
param(
    [string]$RemoteHost = '47.102.61.215',
    [string]$RemoteUser = 'root',
    [int]$RemotePort = 22,
    [string]$KeyPath = '',
    [switch]$SyncToLocal,
    [switch]$Interactive
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$runtimeDir = Join-Path $projectRoot 'runtime'
$backupRoot = Join-Path $runtimeDir 'cloud-backups'
$sshPath = Join-Path $env:WINDIR 'System32\OpenSSH\ssh.exe'
$scpPath = Join-Path $env:WINDIR 'System32\OpenSSH\scp.exe'

if (-not (Test-Path -LiteralPath $sshPath)) { throw '未找到 OpenSSH 客户端 (ssh.exe)。' }
if (-not (Test-Path -LiteralPath $scpPath)) { throw '未找到 OpenSSH 客户端 (scp.exe)。' }

if (-not $KeyPath) {
    $candidates = @(
        (Join-Path $env:USERPROFILE '.ssh\courtwise_ecs_transfer_20261116'),
        (Join-Path $env:USERPROFILE '.ssh\id_ed25519'),
        (Join-Path $env:USERPROFILE '.ssh\id_rsa')
    )
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            $KeyPath = $candidate
            break
        }
    }
}

$sshBaseArgs = @('-p', "$RemotePort", '-o', 'StrictHostKeyChecking=accept-new')
$scpBaseArgs = @('-P', "$RemotePort", '-o', 'StrictHostKeyChecking=accept-new')
if ($KeyPath -and (Test-Path -LiteralPath $KeyPath -PathType Leaf)) {
    $sshBaseArgs += @('-i', $KeyPath)
    $scpBaseArgs += @('-i', $KeyPath)
    Write-Host "使用 SSH 私钥：$KeyPath"
}

Write-Host "[1/3] 正在云端 $RemoteUser@$RemoteHost 执行 SQLite 在线一致性备份..."
$rawOutput = & $sshPath @sshBaseArgs "$RemoteUser@$RemoteHost" 'python3 /opt/fittrace/scripts/backup_db.py'
if ($LASTEXITCODE -ne 0) {
    throw "云端备份命令失败（退出码 $LASTEXITCODE）。"
}

$jsonLine = ($rawOutput | Where-Object { $_.Trim().StartsWith('{') } | Select-Object -Last 1)
if (-not $jsonLine) {
    throw "未收到有效的云端备份清单输出：$rawOutput"
}
$manifest = $jsonLine | ConvertFrom-Json
$timestamp = $manifest.timestamp
$remoteDir = $manifest.backup_dir
$localDir = Join-Path $backupRoot $timestamp
New-Item -ItemType Directory -Path $localDir -Force | Out-Null

Write-Host "[2/3] 正在下载备份文件到：$localDir"
Push-Location -LiteralPath $localDir
try {
    & $scpPath @scpBaseArgs "${RemoteUser}@${RemoteHost}:${remoteDir}/*" "."
    if ($LASTEXITCODE -ne 0) {
        throw "下载备份文件失败（退出码 $LASTEXITCODE）。"
    }
} finally {
    Pop-Location
}

Write-Host "[3/3] 正在校验 SHA-256 完整性..."
$sumFile = Join-Path $localDir 'SHA256SUMS'
if (-not (Test-Path -LiteralPath $sumFile)) {
    throw "缺少校验文件：$sumFile"
}
$lines = Get-Content -LiteralPath $sumFile | Where-Object { $_.Trim() -ne '' }
foreach ($line in $lines) {
    $parts = $line -split '\s+', 2
    $expected = $parts[0].Trim().ToLowerInvariant()
    $fileName = $parts[1].Trim()
    $targetFile = Join-Path $localDir $fileName
    if (-not (Test-Path -LiteralPath $targetFile)) {
        throw "缺少备份文件：$targetFile"
    }
    $actual = (Get-FileHash -LiteralPath $targetFile -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $expected) {
        throw "文件校验失败：$fileName (期望 $expected，实际 $actual)"
    }
    $sizeKB = [Math]::Round((Get-Item -LiteralPath $targetFile).Length / 1024, 1)
    Write-Host "  OK  $fileName ($sizeKB KB)"
}

Write-Host ""
Write-Host "云端数据库备份已完成并校验通过！"
Write-Host "本地备份路径：$localDir"

$shouldSync = $SyncToLocal.IsPresent
if (-not $shouldSync -and $Interactive.IsPresent) {
    Write-Host ""
    $answer = Read-Host '是否将该云端备份同步覆盖到本地 runtime 数据库？(输入 Y 确认，直接回车仅保留备份)'
    if ($answer -match '^(y|yes)$') {
        $shouldSync = $true
    }
}

if ($shouldSync) {
    if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) {
        throw '检测到本机 8000 端口仍在运行本地服务，请先运行“停止.cmd”再同步到本地数据库，避免 SQLite 写入冲突。'
    }
    $preSyncDir = Join-Path $runtimeDir ("local-pre-sync-backups\" + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    New-Item -ItemType Directory -Path $preSyncDir -Force | Out-Null
    foreach ($dbName in @('state.sqlite3', 'knowledge-wiki.sqlite3')) {
        $cloudDb = Join-Path $localDir $dbName
        $localDb = Join-Path $runtimeDir $dbName
        if (Test-Path -LiteralPath $cloudDb) {
            if (Test-Path -LiteralPath $localDb) {
                Copy-Item -LiteralPath $localDb -Destination (Join-Path $preSyncDir $dbName) -Force
            }
            Copy-Item -LiteralPath $cloudDb -Destination $localDb -Force
            Write-Host "已同步到本地：$localDb"
        }
    }
    Write-Host "同步前原本地数据库已自动留档在：$preSyncDir"
}
