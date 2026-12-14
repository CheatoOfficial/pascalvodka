@echo off
rem ---------------------------------------------------------------
rem  vodka-bench on this package: frozen camera shots, passes run with
rem  nobody at the PC, a report at the end. See bench\README.md.
rem
rem  Run-Bench.cmd                         the ready series, to pick one
rem  Run-Bench.cmd gtx10-settings          one series (about 2 hours)
rem  Run-Bench.cmd gtx10-settings --dry-run   what it would do, nothing launched
rem ---------------------------------------------------------------
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run-series.ps1" %*
set "CODE=%ERRORLEVEL%"
rem Double-clicked (no arguments): keep the window open to read the end.
if "%~1"=="" (
    echo.
    pause
)
exit /b %CODE%
