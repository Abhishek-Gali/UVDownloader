@echo off
title Universal Video Downloader - Native Studio
cd /d "%~dp0"

set "NATIVE_EXE=native_gui\bin\UniversalVideoDownloaderStudio.exe"
set "NATIVE_DLL=native_gui\bin\uvd_native_core.dll"

if not exist "%NATIVE_EXE%" goto build_native
if not exist "%NATIVE_DLL%" goto build_native
goto launch_native

:build_native
echo =====================================================================
echo  Building Universal Video Downloader Native Studio (Rust + C# WPF)
echo =====================================================================
powershell -NoProfile -ExecutionPolicy Bypass -File "native_gui\build.ps1"
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ERROR] Build failed with exit code %ERRORLEVEL%.
    pause
    exit /b %ERRORLEVEL%
)

:launch_native
start "" "%NATIVE_EXE%"
exit /b 0
