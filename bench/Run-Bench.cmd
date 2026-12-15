@echo off
rem ---------------------------------------------------------------
rem  vodka-bench on this package: 26 views on set camera paths, passes run
rem  with nobody at the PC, a report at the end. See bench\README.md.
rem
rem  Run-Bench.cmd                         the ready series, to pick one
rem  Run-Bench.cmd gtx10-settings          one series (about 7 hours, a night)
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
