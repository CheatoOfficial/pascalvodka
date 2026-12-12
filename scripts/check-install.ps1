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

# 3. the patch's own folder, also beside the exe; the proxy looks for tools\
#    next to itself, so either layout is accepted
$conv = @((Join-Path $root 'tools\meshemu-conv.exe'), (Join-Path $root 'meshemu\tools\meshemu-conv.exe')) |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if ($conv) { Pass ('converter: ' + $conv.Replace($root + '\', '')) }
else { Fail 'meshemu-conv.exe (tools\ or meshemu\tools\)' 're-extract the release ZIP; without its converter the proxy skips every mesh draw' }

# 4. the indirect-light stand-in: without it interiors are dark
if (Test-Path (Join-Path $root 'ambient-live.txt')) { Pass 'ambient-live.txt (indirect light)' }
else { Fail 'ambient-live.txt' 're-extract the release ZIP, or copy ambient-live-defaut.txt to ambient-live.txt' }

# 5. FSR
$fsr = Join-Path $root 'fsr\amd_fidelityfx_loader_dx12.dll'
if (Test-Path $fsr) { Pass 'fsr\ (FidelityFX loader)' }
else { Fail 'fsr\amd_fidelityfx_loader_dx12.dll' '.\scripts\get-runtimes.ps1 -Components FSR' }

# 6. the Windows D3D12 runtime: the layer needs enhanced barriers (D3D12_OPTIONS12),
#    which only Windows 11 24H2 and newer ship. Older builds make no device at all.
$core = Join-Path $env:SystemRoot 'System32\D3D12Core.dll'
$osBuild = [Environment]::OSVersion.Version.Build
if ($osBuild -lt 26100) {
    Fail ("Windows 11 24H2 or newer (this is build " + $osBuild + ")") 'the layer needs D3D12 enhanced barriers (D3D12_OPTIONS12), which Windows 10 and older Windows 11 builds do not have; it cannot make a device there'
} elseif (Test-Path $core) {
    $ver = (Get-Item $core).VersionInfo.FileVersion
    Pass ("Windows build " + $osBuild + ", D3D12Core " + $ver + " (enhanced barriers)")
} else {
    Pass ("Windows build " + $osBuild)
}

# 7. the Agility SDK must NOT be there on Pascal unless AGILITY=0
$agility = Join-Path $root 'D3D12\D3D12Core.dll'
if (Test-Path $agility) {
    if ($env:LARP_AGILITY -eq '0') { Pass 'D3D12\ present and LARP_AGILITY=0' }
    else { Fail 'D3D12\D3D12Core.dll is present but LARP_AGILITY is not 0' 'set LARP_AGILITY=0, or delete the D3D12 folder (this package does not ship it)' }
} else {
    Pass 'no D3D12\ folder (Windows own runtime is used - correct for GTX 10)'
}

# 8. the game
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

# 9. how to launch
Write-Host ""
if ($bad -eq 0) {
    Write-Host "All checks passed. Start it with:" -ForegroundColor White
    Write-Host "  .\Run-Pascal.cmd          (uses the imported folder)"
    Write-Host "  .\Install.cmd             (does everything, then starts it)"
} else {
    Write-Host ("$bad thing(s) missing. Fix those above, then run this again.") -ForegroundColor Yellow
}
Write-Host ""
