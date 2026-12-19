@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0workflows\scripts\start-reverse-tunnel.ps1" -RemoteHost 101.201.105.223 -PublicOrigin http://101.201.105.223
pause
