# One-command install for this package.
#   powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1 "F:\Games\YourGameFolder"
#   powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1          (asks for the folder)
#
# Does, in order: the FSR runtime, the game folder, the preflight, then launches.
param(
    [string]$GameFolder,
    [switch]$NoLaunch,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$fail = 0

function Step([string]$n, [string]$what) {
    Write-Host ''
    Write-Host ("[$n] " + $what) -ForegroundColor White
}

Write-Host ''
Write-Host 'PascalVodka - install' -ForegroundColor Cyan
Write-Host ("  package : " + $root)

# 1. the layer is in the package already
Step 1 'Checking the package'
$missing = @()
foreach ($f in @('vodka.exe', 'd3d12.dll', 'Run-Pascal.cmd')) {
    if (Test-Path (Join-Path $root $f)) { Write-Host ("  ok   " + $f) -ForegroundColor Green }
    else { Write-Host ("  MISS " + $f) -ForegroundColor Red; $missing += $f }
}
if (-not (Test-Path (Join-Path $root 'meshemu\tools\meshemu-conv.exe'))) {
    Write-Host '  MISS meshemu\tools\meshemu-conv.exe' -ForegroundColor Red
    $missing += 'meshemu'
}
if ($missing) {
    Write-Host ''
    Write-Host 'The ZIP did not extract completely. Extract it again and re-run.' -ForegroundColor Yellow
    exit 1
}

# 2. FSR
Step 2 'Upscaler runtime (FSR)'
if (Test-Path (Join-Path $root 'fsr\amd_fidelityfx_loader_dx12.dll')) {
    Write-Host '  ok   fsr\ already there' -ForegroundColor Green
} else {
    $get = Join-Path $root 'scripts\get-runtimes.ps1'
    if (Test-Path $get) {
        Write-Host '  fetching FidelityFX (verified SHA-256, a few MB)...'
        & $get -Components FSR
        if (Test-Path (Join-Path $root 'fsr\amd_fidelityfx_loader_dx12.dll')) {
            Write-Host '  ok   fsr\ installed' -ForegroundColor Green
        } else {
            Write-Host '  FSR download failed - run .\scripts\get-runtimes.ps1 -Components FSR by hand' -ForegroundColor Yellow
            $fail++
        }
    } else {
        Write-Host '  MISS scripts\get-runtimes.ps1' -ForegroundColor Red
        $fail++
    }
}

# 3. the game folder
Step 3 'Game folder'
$import = Join-Path $root 'scripts\import-game.ps1'
if (-not (Test-Path $import)) {
    Write-Host '  MISS scripts\import-game.ps1' -ForegroundColor Red
    $fail++
} else {
    if ($GameFolder) { & $import -GameFolder $GameFolder -Force }
    elseif (Test-Path (Join-Path $root 'game-path.txt')) {
        Write-Host '  already imported:'
        & $import
    } else {
        Write-Host '  Where is the game? It is the folder holding game_scarlett_master.exe.'
        & $import
    }
    if ($LASTEXITCODE -ne 0) { $fail++ }
}

# 4. preflight
Step 4 'Preflight'
$check = Join-Path $root 'scripts\check-install.ps1'
if (Test-Path $check) { & $check } else { Write-Host '  MISS scripts\check-install.ps1' -ForegroundColor Red; $fail++ }

if ($fail) {
    Write-Host ''
    Write-Host ("$fail step(s) need attention - see above.") -ForegroundColor Yellow
    Write-Host 'Fix those and run this again; nothing else is required.'
    exit 1
}

# 5. play
Write-Host ''
Write-Host 'Ready.' -ForegroundColor Green
if ($NoLaunch) {
    Write-Host 'Start it with:  .\Run-Pascal.cmd'
    exit 0
}
Write-Host 'Starting the game (first launch compiles pipelines, once)...' -ForegroundColor Cyan
Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', (Join-Path $root 'Run-Pascal.cmd') -WorkingDirectory $root
exit 0
