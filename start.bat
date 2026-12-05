@echo off
cd /d "%~dp0"
title TW-Exchange-Rate Server

echo ================================================
echo   TW-Exchange-Rate Local Server
echo ================================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [1/2] Creating .venv...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create venv. Please install Python first.
        pause
        exit /b 1
    )
    echo [2/2] Installing requirements.txt...
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [ERROR] Failed to install requirements.txt.
        pause
        exit /b 1
    )
)

echo [INFO] Starting Flask server at http://127.0.0.1:5000
echo [INFO] Press Ctrl+C to stop.
echo.

start "" cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:5000"
".venv\Scripts\python.exe" main.py

echo.
echo [INFO] Server stopped.
pause
