@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Creating Python virtual environment for Poltermouse...
    python -m venv .venv
    if errorlevel 1 (
        echo ERROR: Python 3.10+ not found on PATH. Install Python from https://python.org
        pause
        exit /b 1
    )
    echo Installing dependencies (Windows audio + vision + WebSockets)...
    ".venv\Scripts\pip.exe" install -r requirements.txt
)

echo Launching Poltermouse Desktop App (Windows Win32)...
".venv\Scripts\python.exe" -m poltermouse.app %*
endlocal
