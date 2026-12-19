@echo off
rem Run PascalVODKA with the AVX1 legacy runtime (Ivy Bridge-class CPUs without AVX2).
rem Use this when the launcher is not used. On first use generate the translated title
rem images from tools\ivb (see README: Legacy CPUs without AVX2):
rem   tools\ivb\make-ivb-images.cmd "C:\path\to\game" "%~dp0cache\images"
if not exist "%~dp0vodka-avx1.exe" (
  echo vodka-avx1.exe not found beside Run-Pascal-AVX1.cmd. Extract the full vodka-win64.zip.
  exit /b 1
)
set "VODKA_EXE=%~dp0vodka-avx1.exe"
call "%~dp0Run-Pascal.cmd" %*
exit /b %ERRORLEVEL%
