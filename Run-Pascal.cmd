@echo off
setlocal
rem ---------------------------------------------------------------
rem  Pascal (GTX 10) launcher for this package.
rem
rem  Usage:  Run-Pascal.cmd "F:\Games\GTA VI\game_scarlett_master.exe"
rem          Run-Pascal.cmd "F:\Games\GTA VI\game_scarlett_master.exe" 2560x1440
rem
rem  Everything below is optional; the defaults are the ones tested on a
rem  GTX 1080 Ti. Edit the values, not the commands.
rem ---------------------------------------------------------------

if "%~1"=="" (
    echo.
    echo   Usage: Run-Pascal.cmd "full\path\to\game_scarlett_master.exe" [WIDTHxHEIGHT]
    echo.
    echo   Find game_scarlett_master.exe in your game folder.
    echo.
    pause
    exit /b 1
)

set "GAME=%~1"
set "LARP_RESOLUTION=%~2"
if "%LARP_RESOLUTION%"=="" set "LARP_RESOLUTION=1920x1080"

rem --- runtimes beside the exe -------------------------------------
rem  No D3D12\ folder ships with this package on purpose: without it the
rem  layer asks Windows for its own D3D12Core.dll, which is what Pascal
rem  cards need. Do NOT copy the Agility SDK (D3D12\) in from another
rem  build; if you do, set LARP_AGILITY=0 as well.
if exist "%~dp0fsr\amd_fidelityfx_loader_dx12.dll" set "LARP_FSR_PATH=%~dp0fsr"
if exist "%~dp0dlss\sl.interposer.dll" set "LARP_DLSS_PATH=%~dp0dlss"
if exist "%~dp0streamline\sl.interposer.dll" set "LARP_STREAMLINE_DIR=%~dp0streamline"

rem --- picture -----------------------------------------------------
rem  0.7 = 1344x756 internal, upscaled to the output above. 0.5-0.55 is
rem  softer and faster; 0.75 was the edge on a 1080 Ti.
set "LARP_UPSCALER=fsr"
set "LARP_UPSCALER_SCALE=0.7"
set "LARP_SHARPENING=0.5"
set "LARP_TEXTURE_DETAIL=0"
rem  mvfg = the layer's own generator (any card). 3x = 60 shown from ~20
rem  rendered. Use 4x for margin against dips.
set "LARP_FRAME_GENERATOR=mvfg"
set "LARP_FRAME_GENERATION=3x"
set "LARP_FG_HUDLESS=1"
set "LARP_FG_TURN_RESET=8"
set "LARP_FRAME_RATE=60"
set "LARP_REFLEX=boost"
set "LARP_DISPLAY_MODE=windowed"
set "LARP_PROMPTS=xbox"
set "LARP_FIRST_PERSON=0"

rem --- diagnostics -------------------------------------------------
set "LARP_HITCH_MS=70"

"%~dp0vodka.exe" run "%GAME%" --execute --console series-s
exit /b %ERRORLEVEL%
