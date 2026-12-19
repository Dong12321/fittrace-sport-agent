@echo off
chcp 65001 >nul
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0workflows\scripts\sync-cloud-db.ps1" -Interactive
pause
