@echo off
title Universal Video Downloader - Web Studio
color 0B
cd /d "%~dp0"

echo =====================================================================
echo  Universal Video Downloader - Web Studio
echo =====================================================================
echo.
echo Starting Web Studio server at http://127.0.0.1:8000 ...
echo The web browser will open automatically.
echo Keep this window open while using the web application.
echo.

if exist "venv\Scripts\python.exe" (
    "venv\Scripts\python.exe" server.py --host 127.0.0.1 --port 8000
) else (
    python server.py --host 127.0.0.1 --port 8000
)

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ERROR] Server exited with error code %ERRORLEVEL%.
    pause
)
