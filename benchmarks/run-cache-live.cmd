@echo off
REM ============================================================================
REM Double-click launcher for the cache-v1 LIVE benchmark (real paid calls).
REM
REM Prerequisites (one time):
REM   1) Copy benchmarks\store\providers.example.json to
REM      benchmarks\store\local\providers.json and fill endpoint / model /
REM      provider_id.
REM   2) Provide the API key: either set the profile's api_key_env (recommended,
REM      e.g. DEEPSEEK_API_KEY) or fill api_key in the local providers file.
REM
REM Any arguments override the defaults, e.g.:
REM   run-cache-live.cmd -Suite cache-v2 -Provider deepseek -AllowPaid
REM ============================================================================
setlocal

set "DEFAULT_ARGS=-Suite cache-v1 -Mode live -Provider deepseek -AllowPaid"
if "%~1"=="" (
  set "ARGS=%DEFAULT_ARGS%"
) else (
  set "ARGS=%*"
)

echo.
echo === cache live benchmark (real paid model calls) ===
set /p CONFIRM="Type YES to continue: "
if /I not "%CONFIRM%"=="YES" (
  echo cancelled.
  pause
  exit /b 2
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run-context.ps1" %ARGS%
set "EXITCODE=%ERRORLEVEL%"

echo.
echo exit code: %EXITCODE%
pause
exit /b %EXITCODE%
