@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
if not exist ".venv\Scripts\python.exe" (
    echo Please run setup first.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -X utf8 -B workflows\check.py %*
set "result=%errorlevel%"
if "%~1"=="" pause
exit /b %result%
