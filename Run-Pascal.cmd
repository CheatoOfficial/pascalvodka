@echo off
setlocal
rem ---------------------------------------------------------------
rem  Pascal (GTX 10) launcher for this package.
rem
rem  First time:  Run-Pascal.cmd "F:\Games\YourGameFolder"
rem  After that:  Run-Pascal.cmd            (the folder is remembered)
rem
rem  Everything below is optional; the defaults are the ones tested on a
rem  GTX 1080 Ti. Edit the values, not the commands.
rem ---------------------------------------------------------------

set "GAME=%~1"
set "LARP_RESOLUTION=%~2"

rem A folder, or the executable itself, or nothing (use the imported one).
if defined GAME (
    if exist "%GAME%\" (
        set "GAMEDIR=%GAME%"
    ) else (
        set "GAMEDIR=%~dp1"
    )
) else (
    if exist "%~dp0game-path.txt" (
        for /f "usebackq delims=" %%p in (`powershell -NoProfile -Command "(Get-Content '%~dp0game-path.txt' -Raw | ConvertFrom-Json).folder"`) do set "GAMEDIR=%%p"
    )
)

if not defined GAMEDIR (
    echo.
    echo   Usage: Run-Pascal.cmd "F:\Games\YourGameFolder"
    echo          or:  Run-Pascal.cmd "F:\Games\YourGameFolder\game_scarlett_master.exe"
    echo          or:  .\scripts\import-game.ps1 "F:\Games\YourGameFolder"   ^(once^)
    echo.
    pause
    exit /b 1
)

set "GAME_EXE=%GAMEDIR%\game_scarlett_master.exe"
if not exist "%GAME_EXE%" (
    echo   No game_scarlett_master.exe in "%GAMEDIR%"
    echo   Point this at the folder that holds it, or run .\scripts\import-game.ps1
    pause
    exit /b 1
)

if "%LARP_RESOLUTION%"=="" set "LARP_RESOLUTION=1920x1080"

rem --- runtimes beside the exe -------------------------------------
rem  No D3D12\ folder ships with this package on purpose: without it the
rem  layer asks Windows for its own D3D12Core.dll, which is what Pascal
rem  cards need. Do NOT copy another build's Agility SDK (D3D12\) in; if
rem  you do, set LARP_AGILITY=0 as well.
if exist "%~dp0fsr\amd_fidelityfx_loader_dx12.dll" set "LARP_FSR_PATH=%~dp0fsr"
if exist "%~dp0dlss\sl.interposer.dll" set "LARP_DLSS_PATH=%~dp0dlss"
if exist "%~dp0streamline\sl.interposer.dll" set "LARP_STREAMLINE_DIR=%~dp0streamline"

rem --- picture -----------------------------------------------------
rem  1.0 = native: the whole output size is rendered (measured: 19 (57)
rem  with the layer's 3x generation). 0.9 = 1728x976 is the faster,
rem  softer step; 0.7 = 1344x752 the next one down.
set "LARP_UPSCALER=fsr"
set "LARP_UPSCALER_SCALE=1.0"
set "LARP_SHARPENING=0.5"
set "LARP_TEXTURE_DETAIL=0"
rem  MVFG 3x was the smoothest on the GTX 1080 Ti in the camera-turn
rem  display-timing test (4x submitted more frames but fewer reached the
rem  display while turning).
set "LARP_FRAME_GENERATOR=mvfg"
set "LARP_RAIN_FIX=1"
set "LARP_FRAME_GENERATION=3x"
set "LARP_FG_HUDLESS=1"
set "LARP_FG_TURN_RESET=8"
rem  Far shadow cascades are drawn: skipping their mesh draws leaves stale
rem  cells in the atlas, which read as hard dark rectangles (issue #37).
set "LARP_SKIP_SHADOW_MESH=0"
set "LARP_FRAME_RATE=60"
set "LARP_REFLEX=boost"
set "LARP_DISPLAY_MODE=windowed"
set "LARP_PROMPTS=auto"
set "LARP_FIRST_PERSON=0"

rem --- light -------------------------------------------------------
rem  The indirect-light stand-in. Without these three the resolve never runs
rem  and interiors go dark (and a CPU-read water target can abort the layer).
set "LARP_AMBIENT=0.8"
set "LARP_AMBIENT_ASIDE=1"
rem The reflection stand-in leaves black ghost silhouettes on moving objects;
rem keep it off. The title's own screen-space reflections stay.
set "LARP_AMBIENT_SPECULAR=0"
if exist "%~dp0ambient-live.txt" set "LARP_AMBIENT_LIVE=%~dp0ambient-live.txt"

rem --- no ray-tracing hardware ---------------------------------------
rem  On a card below ray-tracing tier 1.1 the layer makes every substituted
rem  ray-tracing site miss by itself, so the lighting passes still run. These
rem  three indirect-light programs walk structures nothing builds: skipping
rem  them avoids the white grain they leave indoors.
set "LARP_SKIP_PIPELINES=f22a76fcb967ee59,b58eb3ca6ee46427,f607780aa8e502d0"

rem --- intro -------------------------------------------------------
rem  Straight to the menu: the intro movie is skipped, story cutscenes
rem  are not. Set to 0 to watch the intro. LARP_SKIP_BINK=1 would skip
rem  every movie, including cutscenes.
set "LARP_SKIP_INTRO=1"

rem --- diagnostics -------------------------------------------------
set "LARP_HITCH_MS=70"

if not defined VODKA_EXE set "VODKA_EXE=%~dp0vodka.exe"
"%VODKA_EXE%" run "%GAME_EXE%" --execute --console series-s
exit /b %ERRORLEVEL%
