@echo off
title Universal Video Downloader Studio
color 0A
cd /d "%~dp0"

echo =====================================================================
echo  Universal Video Downloader Studio (Native Desktop GUI)
echo =====================================================================
echo.
echo Launching native desktop application...
echo Keeping this terminal console active to stream live download logs.
echo.

if exist "venv\Scripts\python.exe" (
    "venv\Scripts\python.exe" gui.py
) else (
    python gui.py
)

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ERROR] Application exited with error code %ERRORLEVEL%.
    pause
)
