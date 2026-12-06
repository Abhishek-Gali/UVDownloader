@echo off
title Universal Video Downloader - Workflow Studio
color 0B
cd /d "%~dp0"

if not defined WORKFLOW_HOST set "WORKFLOW_HOST=127.0.0.1"
if not defined WORKFLOW_PORT set "WORKFLOW_PORT=8001"
if not "%~1"=="" set "WORKFLOW_PORT=%~1"
if not "%~2"=="" (
    set "WORKFLOW_HOST=%~1"
    set "WORKFLOW_PORT=%~2"
)

echo =====================================================================
echo  Universal Video Downloader - Workflow Studio
echo =====================================================================
echo.
echo Starting Workflow Studio server at http://%WORKFLOW_HOST%:%WORKFLOW_PORT% ...
echo The web browser will open automatically.
echo Keep this window open while using the Workflow Studio.
echo.

if exist "venv\Scripts\python.exe" (
    "venv\Scripts\python.exe" -m workflow_engine.server --host %WORKFLOW_HOST% --port %WORKFLOW_PORT%
) else (
    python -m workflow_engine.server --host %WORKFLOW_HOST% --port %WORKFLOW_PORT%
)

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ERROR] Workflow Studio server exited with error code %ERRORLEVEL%.
    pause
)
