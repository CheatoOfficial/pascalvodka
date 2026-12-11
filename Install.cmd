@echo off
rem One-click install: double-click this, or drag your game folder onto it.
rem   Install.cmd "F:\Games\YourGameFolder"
setlocal
set "ARGS=%*"
if "%~1"=="" (
    set /p "GAME=Game folder (the one with game_scarlett_master.exe): "
    set "ARGS=%GAME%"
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install.ps1" %ARGS%
echo.
pause
