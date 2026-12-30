@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0scripts\install.ps1" -Mode check
set "result=%errorlevel%"
pause
exit /b %result%
