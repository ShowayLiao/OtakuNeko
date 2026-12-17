@echo off
rem Shortcut for Docker Compose mode. Starts start_all.ps1 docker and keeps the window open.
setlocal
chcp 65001 >nul
call "%~dp0start_all.bat" docker
set "OTK_EXIT=%errorlevel%"
echo.
pause
exit /b %OTK_EXIT%
