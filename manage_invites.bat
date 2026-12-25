@echo off
rem OtakuNeko interactive trial invite manager (Windows wrapper).
rem Double-click to open the interactive menu, or run: manage_invites.bat [-Target preview|production]
setlocal
chcp 65001 >nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\manage_invites.ps1" %*
set "OTK_EXIT=%errorlevel%"
if not "%OTK_EXIT%"=="0" if "%~1"=="" (
    echo [ERROR] Invite manager exited with code %OTK_EXIT%.
    pause
)
exit /b %OTK_EXIT%
