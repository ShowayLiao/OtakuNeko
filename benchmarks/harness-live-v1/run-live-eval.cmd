@echo off
chcp 65001 >nul
setlocal
set "SCRIPT_DIR=%~dp0"
set "PS1=%SCRIPT_DIR%run-live-eval.ps1"

if not "%~1"=="" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%PS1%" %*
    exit /b %ERRORLEVEL%
)

echo ============================================================
echo   OtakuNeko Harness Live LLM Evaluation Launcher
echo ============================================================
echo   1) Quick Acceptance (01-20, single session)
echo   2) Full Dataset (01-100, skips #96 sync by default)
echo   3) Stress Test (#101 Section 11 end-to-end)
echo   4) Custom Group or Case Range
echo   5) Resume Interrupted / Failed Run
echo   6) Repack Offline LLM Judge Bundle
echo   7) List Groups and Cases
echo ============================================================
set /p "CHOICE=Select [1-7]: "

if "%CHOICE%"=="1" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%PS1%" -Group quick
    goto :done
)
if "%CHOICE%"=="2" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%PS1%" -Group full
    goto :done
)
if "%CHOICE%"=="3" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%PS1%" -Group stress
    goto :done
)
if "%CHOICE%"=="4" (
    set /p "GRP=Group (e.g. G01,G02 or all): "
    set /p "FROMID=From ID (optional, e.g. 01): "
    set /p "TOID=To ID (optional, e.g. 20): "
    if "%GRP%"=="" set "GRP=all"
    set "EXTRA="
    if not "%FROMID%"=="" set "EXTRA=%EXTRA% -From %FROMID%"
    if not "%TOID%"=="" set "EXTRA=%EXTRA% -To %TOID%"
    powershell -NoProfile -ExecutionPolicy Bypass -File "%PS1%" -Group %GRP% %EXTRA%
    goto :done
)
if "%CHOICE%"=="5" (
    set /p "RID=Run ID to resume (folder name under runs\): "
    powershell -NoProfile -ExecutionPolicy Bypass -File "%PS1%" -Resume "%RID%"
    goto :done
)
if "%CHOICE%"=="6" (
    set /p "RID=Run ID to repack (folder name under runs\): "
    powershell -NoProfile -ExecutionPolicy Bypass -File "%PS1%" -PackRunId "%RID%"
    goto :done
)
if "%CHOICE%"=="7" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%PS1%" -List
    goto :done
)

echo Invalid selection.
:done
echo.
pause
