@echo off
rem show-usage.cmd: print the Token Usage / cache metrics of one benchmark run.
rem   show-usage.cmd                 -> latest run under benchmarks\cache-v1\runs
rem   show-usage.cmd <run_id>        -> specific run id (prefix match allowed)
setlocal
set "HERE=%~dp0"
set "VENV_PY=%HERE%..\backend\.venv\Scripts\python.exe"
if exist "%VENV_PY%" (
    "%VENV_PY%" "%HERE%show_usage.py" %*
    goto :done
)
cd /d "%HERE%..\backend"
uv run --locked python "%HERE%show_usage.py" %*
:done
if errorlevel 1 pause
