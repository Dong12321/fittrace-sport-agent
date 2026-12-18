# 在阿里云 ECS（Windows Server）上以“管理员”身份运行一次。
# 作用：把本机隧道公钥与运维公钥注册回服务器，并修正 authorized_keys 的 ACL。
# 不包含任何密码，不修改 sshd_config 的其他策略。

$ErrorActionPreference = 'Stop'

# 隧道专用公钥：只允许反向监听 127.0.0.1:18000，不给交互 shell 能力
$tunnelKey = 'no-pty,no-agent-forwarding,no-x11-forwarding,no-user-rc,permitlisten="127.0.0.1:18000" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIDdhI0aHoLStnGbpRTOktMgjZrkW1QMnKi8nS42JCyTB courtwise-reverse-tunnel'

# 运维公钥：用于日常 SSH 管理与排查
$adminKey = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHdGYInBRZ38Gyn6ZpCn0rd79/0HzqgYL3hBQYMv+CZ8 administrator@DESKTOP-K970MUI'

$sshdConfig = Join-Path $env:ProgramData 'ssh\sshd_config'
if (Test-Path -LiteralPath $sshdConfig) {
    Write-Host '--- sshd_config 关键项 ---'
    Select-String -Path $sshdConfig -Pattern 'AuthorizedKeysFile', 'PubkeyAuthentication', 'PasswordAuthentication' |
        ForEach-Object { $_.Line }
}

$targets = @(
    (Join-Path $env:ProgramData 'ssh\administrators_authorized_keys'),
    (Join-Path $env:ProgramData 'SSH\Users\Administrator\authorized_keys')
)

foreach ($path in $targets) {
    $dir = Split-Path $path -Parent
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
    Set-Content -LiteralPath $path -Value @($tunnelKey, $adminKey) -Encoding ascii
    & icacls.exe $path /inheritance:r /grant 'Administrators:F' /grant 'SYSTEM:F' | Out-Null
    Write-Host "已写入 $path"
}

Restart-Service sshd
Start-Sleep -Seconds 2
Get-Service sshd | Format-Table Status, Name
netstat -ano | findstr ':22'
