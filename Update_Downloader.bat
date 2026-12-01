@echo off
title Update Universal Video Downloader
color 0B
cd /d "%~dp0"

echo =====================================================================
echo  Universal Video Downloader - Self Updater
echo =====================================================================
echo.

if exist "venv\Scripts\python.exe" (
    "venv\Scripts\python.exe" download.py --update
) else (
    python download.py --update
)

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ERROR] Update failed with error code %ERRORLEVEL%.
) else (
    echo.
    echo Update check complete. You can now launch the downloader.
)
pause
