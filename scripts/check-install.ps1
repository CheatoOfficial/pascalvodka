# Checks a PascalVodka install and says exactly what is missing.
# Run it from the extracted folder:  powershell -ExecutionPolicy Bypass -File .\scripts\check-install.ps1
param([string]$GameExe = '')

$ErrorActionPreference = 'SilentlyContinue'
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$ok = 0; $bad = 0

function Pass([string]$m) { Write-Host ("  [ok]   " + $m) -ForegroundColor Green; $script:ok++ }
function Fail([string]$m, [string]$fix) { Write-Host ("  [MISS] " + $m) -ForegroundColor Red; Write-Host ("         fix: " + $fix) -ForegroundColor Yellow; $script:bad++ }
function Info([string]$m) { Write-Host ("  [info] " + $m) -ForegroundColor Cyan }

Write-Host ""
Write-Host "PascalVodka install check - $root" -ForegroundColor White
Write-Host ""

# 1. the layer
if (Test-Path (Join-Path $root 'vodka.exe')) { Pass 'vodka.exe' } else { Fail 'vodka.exe' 'extract the release ZIP again' }

# 2. the mesh proxy: it must be BESIDE vodka.exe - the layer loads it by that path
$proxy = Join-Path $root 'd3d12.dll'
if (Test-Path $proxy) {
    $len = (Get-Item $proxy).Length
    if ($len -eq 698880) { Pass ("d3d12.dll (mesh proxy, " + $len + " bytes)") }
    else { Info ("d3d12.dll is " + $len + " bytes, expected 698880 - probably a different pack version") }
} else {
    Fail 'd3d12.dll beside vodka.exe (mesh-shader proxy)' 're-extract the release ZIP; without it the world renders almost empty'
}

# 3. the patch's own folder, also beside the exe
$conv = Join-Path $root 'meshemu\tools\meshemu-conv.exe'
if (Test-Path $conv) { Pass 'meshemu\ (skip lists and converter)' }
else { Fail 'meshemu\tools\meshemu-conv.exe' 're-extract the release ZIP; the proxy needs its converter and skip lists' }

# 4. FSR
$fsr = Join-Path $root 'fsr\amd_fidelityfx_loader_dx12.dll'
if (Test-Path $fsr) { Pass 'fsr\ (FidelityFX loader)' }
else { Fail 'fsr\amd_fidelityfx_loader_dx12.dll' '.\scripts\get-runtimes.ps1 -Components FSR' }

# 5. the Agility SDK must NOT be there on Pascal unless AGILITY=0
$agility = Join-Path $root 'D3D12\D3D12Core.dll'
if (Test-Path $agility) {
    if ($env:LARP_AGILITY -eq '0') { Pass 'D3D12\ present and LARP_AGILITY=0' }
    else { Fail 'D3D12\D3D12Core.dll is present but LARP_AGILITY is not 0' 'set LARP_AGILITY=0, or delete the D3D12 folder (this package does not ship it)' }
} else {
    Pass 'no D3D12\ folder (Windows own runtime is used - correct for GTX 10)'
}

# 6. the game
if (-not $GameExe) { $GameExe = $env:PASCALVODKA_GAME }
if (-not $GameExe) {
    $remember = Join-Path $root 'game-path.txt'
    if (Test-Path $remember) { $GameExe = (Get-Content $remember -Raw | ConvertFrom-Json).exe }
}
if ($GameExe) {
    if (Test-Path $GameExe) { Pass ("game: " + $GameExe) }
    else { Fail ("game not found: " + $GameExe) 'pass the full path to game_scarlett_master.exe' }
} else {
    Info 'game path not given - pass it as the first argument to check it too'
}

# 7. how to launch
Write-Host ""
if ($bad -eq 0) {
    Write-Host "All checks passed. Start it with:" -ForegroundColor White
    Write-Host ('  Run-Pascal.cmd "<your game folder>\game_scarlett_master.exe"' + $(if ($GameExe) { '' } else { '' }))
    Write-Host "  or open vodka-launcher.exe and point it at the game folder."
} else {
    Write-Host ("$bad thing(s) missing. Fix those above, then run this again.") -ForegroundColor Yellow
}
Write-Host ""
