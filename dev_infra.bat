@echo off
rem This helper launched the legacy PostgreSQL/Redis containers of the old V2 stack.
rem The current stack uses SQLite and one launcher: start_all.bat
setlocal
chcp 65001 >nul
echo.
echo  [Deprecated] dev_infra.bat was part of the legacy V2 stack (PostgreSQL + Redis).
echo  The current stack uses SQLite and needs no separate infrastructure.
echo.
echo  Please use one of:
echo    start_all.bat          Open the launcher menu (local / docker / stop / check)
echo    start_all.bat local    Bare-metal start (recommended)
echo    start_all.bat docker   Docker Compose start
echo.
pause
exit /b 0
