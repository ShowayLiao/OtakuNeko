@echo off
rem OtakuNeko local launcher (Windows wrapper).
rem All logic lives in start_all.ps1 (UTF-8 with BOM) to avoid batch-code-page issues.
rem Usage: double-click for the menu, or run: start_all.bat local|docker|cloud-preview|restart|stop|check
rem Local cloud: cloud-update | cloud-frontend | cloud-backend | cloud-dev
setlocal
chcp 65001 >nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_all.ps1" %*
set "OTK_EXIT=%errorlevel%"
if not "%OTK_EXIT%"=="0" if "%~1"=="" (
    echo [ERROR] Launcher failed. See the error above.
    pause
)
exit /b %OTK_EXIT%
