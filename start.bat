@echo off
setlocal
cd /d "%~dp0"
if not exist "PaperBanana\.venv\Scripts\python.exe" (
    echo Please run install.bat first. Choose 1 or 2.
    pause
    exit /b 1
)
echo Launching Figure Studio. Keep this window open while using the app.
"PaperBanana\.venv\Scripts\python.exe" -B -X utf8 -u figure_studio.py
if errorlevel 1 pause
