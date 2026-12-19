@echo off
setlocal
rem Generate AVX1-translated title images (victory-ivb-*.dll) from your own game copy.
rem Run this once on any PC (or on the legacy PC itself) before launching with vodka-avx1.exe.
if "%~1"=="" (
  echo Usage: make-ivb-images.cmd "path\to\game folder" ["path\to\cache\images"]
  echo Example: make-ivb-images.cmd "C:\Games\GTA6" "C:\Games\vodka-win64\cache\images"
  exit /b 2
)
set "GAME=%~1"
set "OUT=%~2"
if "%OUT%"=="" set "OUT=%CD%\cache\images"
py -3.12 -c "import iced_x86, blake3" 2>nul
if errorlevel 1 (
  echo Installing the translator requirements ^(Python 3.12 packages^)...
  py -3.12 -m pip install --user -r "%~dp0requirements.txt" || exit /b 1
)
py -3.12 "%~dp0aot_patch_pe.py" --game-dir "%GAME%" --out-dir "%OUT%"
exit /b %ERRORLEVEL%
