# Runs a ready-made vodka-bench series on this package, with nobody at the PC. Called by
# Run-Bench.cmd; see bench\README.md.
#
#   Run-Bench.cmd                              the ready series, to pick one
#   Run-Bench.cmd <series> [options]           runs bench\series\<series>.json
#
# Options (the others go to vodka_series.py as they are):
#   --dry-run          the passes and their switches, and the bench's plan for the base; nothing launched
#   --settings <file>  the game settings to measure with (a settings.ini of the F10 menu)
#   --no-settings      the bench's own game settings, not the player's
#   --name <name>      the series' name (default: <series>-<yyyyMMdd>; the same name resumes a series)
#   --fresh, --rapport, --recalcul, --resume-paused   (vodka_series.py)
#
# Everything is found from this folder: the port is ..\vodka.exe, the base is ..\Run-Pascal.cmd,
# the game folder is ..\game-path.txt (asked once if missing). The bench and its tools are in this
# folder. The data folder (results, shader cache, series) is chosen at the first series by
# vodka_series.py itself, and never a synced folder.
$ErrorActionPreference = 'Stop'

$bench = $PSScriptRoot
$root = Split-Path -Parent $bench
$seriesDir = Join-Path $bench 'series'
$exe = Join-Path $bench 'vodka-bench.exe'
$tool = Join-Path $bench 'tools\vodka_series.py'
$interactive = [Environment]::UserInteractive -and -not [Console]::IsInputRedirected

function Stop-Bench([string]$Why) {
    Write-Host ''
    Write-Host $Why -ForegroundColor Yellow
    exit 2
}

# --- arguments ------------------------------------------------------------------------------
$series = $null
$settingsArg = $null
$noSettings = $false
$name = $null
$pass = New-Object System.Collections.Generic.List[string]
for ($i = 0; $i -lt $args.Count; $i++) {
    $a = [string]$args[$i]
    switch -Regex ($a) {
        '^--settings$' { $i++; $settingsArg = [string]$args[$i]; continue }
        '^--no-settings$' { $noSettings = $true; continue }
        '^--name$' { $i++; $name = [string]$args[$i]; continue }
        '^--(dry-run|fresh|rapport|recalcul|resume-paused)$' { $pass.Add($a); continue }
        '^-' { Stop-Bench "Unknown option: $a (see bench\README.md)" }
        default {
            if ($series) { Stop-Bench "One series at a time: $series, then $a?" }
            $series = $a
        }
    }
}
$dry = $pass.Contains('--dry-run')
$offline = $dry -or $pass.Contains('--rapport') -or $pass.Contains('--recalcul') -or $pass.Contains('--resume-paused')

# --- the series -----------------------------------------------------------------------------
# (first-run first: it is the one to run before the others)
$ready = @(Get-ChildItem -LiteralPath $seriesDir -Filter '*.json' -File -ErrorAction SilentlyContinue |
    Sort-Object @{ Expression = { $_.BaseName -ne 'first-run' } }, Name)
if (-not $ready) { Stop-Bench "No series in $seriesDir." }
if (-not $series) {
    Write-Host ''
    Write-Host 'vodka-bench: the ready series' -ForegroundColor Cyan
    $n = 0
    foreach ($f in $ready) {
        $n++
        $spec = Get-Content -LiteralPath $f.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
        Write-Host ("  {0}. {1,-16} {2}" -f $n, $f.BaseName, $spec.description)
    }
    Write-Host ''
    if (-not $interactive) { Stop-Bench 'Name one: Run-Bench.cmd <series> (add --dry-run to see it first).' }
    $pick = (Read-Host 'Number or name (empty: stop)').Trim()
    if (-not $pick) { exit 0 }
    if ($pick -match '^\d+$' -and [int]$pick -ge 1 -and [int]$pick -le $ready.Count) { $series = $ready[[int]$pick - 1].BaseName }
    else { $series = $pick }
}
$template = Join-Path $seriesDir (($series -replace '\.json$', '') + '.json')
if (-not (Test-Path -LiteralPath $template -PathType Leaf)) {
    Stop-Bench "No series '$series' in $seriesDir. Ready: $(($ready | ForEach-Object BaseName) -join ', ')."
}
$spec = Get-Content -LiteralPath $template -Raw -Encoding UTF8 | ConvertFrom-Json

# --- what the bench needs -------------------------------------------------------------------
foreach ($need in @($exe, $tool)) {
    if (-not (Test-Path -LiteralPath $need -PathType Leaf)) {
        Stop-Bench ("Missing: $need`nThe bench comes with the package (scripts\build-release.ps1), or is put into an install " +
            "with scripts\package-bench.ps1 -BenchRepo <vodka-bench checkout> -Destination <install>.")
    }
}
$port = Join-Path $root 'vodka.exe'
$runPascal = Join-Path $root 'Run-Pascal.cmd'
foreach ($need in @($port, $runPascal)) {
    if (-not (Test-Path -LiteralPath $need -PathType Leaf)) { Stop-Bench "Missing: $need (the bench folder belongs beside vodka.exe and Run-Pascal.cmd)." }
}

# Python 3.11 or later, for the series tool (standard library only).
$python = $null
foreach ($cand in @(@('py', '-3'), @('python'), @('python3'))) {
    $cmd = Get-Command $cand[0] -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $cmd) { continue }
    $pre = @($cand | Select-Object -Skip 1)
    # (the Store's stand-in for python.exe answers with an error, not a version; Windows PowerShell
    # would stop on a native command's stderr under 'Stop')
    $ErrorActionPreference = 'Continue'
    try { $ok = & $cmd.Source @pre -c 'import sys; print(int(sys.version_info >= (3, 11)))' 2>$null } catch { $ok = $null }
    $ErrorActionPreference = 'Stop'
    if ($LASTEXITCODE -eq 0 -and "$ok".Trim() -eq '1') { $python = @($cmd.Source) + $pre; break }
}
if (-not $python) {
    Stop-Bench ("Python 3.11 or later is needed for a series (python.org, tick ""Add python.exe to PATH"").`n" +
        "Without it, one pass can still be run from vodka-bench.exe's own window.")
}

# The game folder: the one Run-Pascal.cmd uses (game-path.txt, written by scripts\import-game.ps1).
$remember = Join-Path $root 'game-path.txt'
$game = $null
if (Test-Path -LiteralPath $remember -PathType Leaf) {
    $raw = (Get-Content -LiteralPath $remember -Raw).Trim()
    try { $game = ($raw | ConvertFrom-Json).folder } catch { $game = $raw }
}
if (-not $game -or -not (Test-Path -LiteralPath (Join-Path $game 'game_scarlett_master.exe') -PathType Leaf)) {
    if (-not $interactive) { Stop-Bench "No game folder: run scripts\import-game.ps1 ""<game folder>"" once, or Run-Bench.cmd at a console." }
    $game = (Read-Host 'Game folder (the one holding game_scarlett_master.exe)').Trim().Trim('"').TrimEnd('\')
    $gameExe = Join-Path $game 'game_scarlett_master.exe'
    if (-not (Test-Path -LiteralPath $gameExe -PathType Leaf)) { Stop-Bench "No game_scarlett_master.exe in $game." }
    # The same file and form as scripts\import-game.ps1, so Run-Pascal.cmd finds it too.
    [pscustomobject]@{ imported = (Get-Date).ToString('o'); folder = $game; exe = $gameExe; exeBytes = (Get-Item -LiteralPath $gameExe).Length } |
        ConvertTo-Json | Set-Content -LiteralPath $remember -Encoding UTF8
    Write-Host "  remembered in $remember"
}

# The player's game settings (the F10 menu's settings.ini): the port's data folder is LARP_DATA_DIR,
# else data\ beside vodka.exe, else %LOCALAPPDATA%\larp\data; ..\data is a PascalVODKA install
# that this folder sits in and shares its data with.
$settings = $null
if ($settingsArg) {
    if (-not (Test-Path -LiteralPath $settingsArg -PathType Leaf)) { Stop-Bench "No file $settingsArg." }
    $settings = (Resolve-Path -LiteralPath $settingsArg).ProviderPath
} elseif (-not $noSettings) {
    $dataDirs = @($env:LARP_DATA_DIR, (Join-Path $root 'data'), (Join-Path (Split-Path -Parent $root) 'data'))
    if ($env:LOCALAPPDATA) { $dataDirs += Join-Path $env:LOCALAPPDATA 'larp\data' }
    foreach ($d in $dataDirs) {
        if (-not $d -or -not (Test-Path -LiteralPath $d -PathType Container)) { continue }
        $found = Get-ChildItem -LiteralPath $d -Directory -ErrorAction SilentlyContinue |
            ForEach-Object { Join-Path $_.FullName 'settings.ini' } | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
            Sort-Object { (Get-Item -LiteralPath $_).LastWriteTimeUtc } -Descending | Select-Object -First 1
        if ($found) { $settings = $found; break }
    }
}

# The bench's preset: made once from a base preset when this PC does not have it yet.
$preset = [string]$spec.preset
if (-not $preset) { Stop-Bench "$template names no ""preset""." }
# One argument for a Windows command line: quoted when it holds a space or a quote, backslashes
# before a quote doubled (Start-Process joins its arguments with spaces and quotes nothing).
function ConvertTo-Argument([string]$Value) {
    if ($Value -and $Value -notmatch '[\s"]') { return $Value }
    '"' + ($Value -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"'
}
function Invoke-Bench([string[]]$BenchArgs) {
    # vodka-bench.exe is a windowed program: its output comes through a file, and Start-Process -Wait waits for it.
    $out = [IO.Path]::GetTempFileName()
    $err = [IO.Path]::GetTempFileName()
    try {
        $line = ($BenchArgs | ForEach-Object { ConvertTo-Argument $_ }) -join ' '
        $p = Start-Process -FilePath $exe -ArgumentList $line -Wait -NoNewWindow -PassThru -RedirectStandardOutput $out -RedirectStandardError $err
        [pscustomobject]@{ Code = $p.ExitCode; Text = ((Get-Content -LiteralPath $out -Raw) + (Get-Content -LiteralPath $err -Raw)) }
    } finally { Remove-Item -LiteralPath $out, $err -Force -ErrorAction SilentlyContinue }
}
if ((Invoke-Bench @('preset', 'show', $preset)).Code -ne 0) {
    if (-not $spec.preset_from) { Stop-Bench "This PC has no preset '$preset' and $template does not say how to make it (""preset_from"")." }
    $make = @('preset', 'create', $preset, '--from', [string]$spec.preset_from)
    foreach ($s in @($spec.preset_set)) { if ($s) { $make += @('--set', [string]$s) } }
    $r = Invoke-Bench $make
    if ($r.Code -ne 0) { Stop-Bench "Could not make the preset '$preset': $($r.Text)" }
    Write-Host "  preset $preset made ($($spec.preset_from), $(@($spec.preset_set) -join ', '))"
}

# --- the series file vodka_series.py runs ---------------------------------------------------
if (-not $name) { $name = '{0}-{1}' -f $spec.name, (Get-Date -Format 'yyyyMMdd') }
$run = [ordered]@{}
foreach ($p in $spec.PSObject.Properties) {
    if ($p.Name -in @('preset_from', 'preset_set')) { continue }
    $run[$p.Name] = $p.Value
}
$run['name'] = $name
$run['layer'] = $port
$run['game'] = $game
$run['base_from'] = $runPascal
$run['exe'] = $exe
if ($settings) { $run['settings_from'] = $settings } else { $run.Remove('settings_from') }
$specDir = Join-Path $env:LOCALAPPDATA 'vodka-bench\series'
New-Item -ItemType Directory -Force -Path $specDir | Out-Null
$specFile = Join-Path $specDir "$name.json"
# UTF-8 without a byte-order mark: json.loads in vodka_series.py reads it as utf-8.
[IO.File]::WriteAllText($specFile, ($run | ConvertTo-Json -Depth 8), (New-Object Text.UTF8Encoding($false)))

Write-Host ''
Write-Host "vodka-bench: series $name ($series)" -ForegroundColor Cyan
Write-Host "  port      $port"
Write-Host "  base      $runPascal"
Write-Host "  game      $game"
Write-Host ("  settings  " + $(if ($settings) { $settings } else { "the bench's own (no settings.ini of the player's used)" }))
Write-Host "  preset    $preset"
Write-Host "  file      $specFile"

# --dry-run: also the bench's own plan for the base, which checks the port, the game folder and the
# preset without launching anything.
if ($dry) {
    # the series' own scenario (the ready series: vodka-complet, all views) and length, as its passes run
    $planArgs = @('launch', '--layer', $port, '--game', $game, '--preset', $preset, '--warm-then-run')
    if ($spec.scenario) { $planArgs += @('--scenario', [string]$spec.scenario) }
    if ($spec.short) { $planArgs += '--short' }
    $plan = Invoke-Bench $planArgs
    Write-Host ''
    Write-Host "vodka-bench's plan (exit code $($plan.Code)):" -ForegroundColor Cyan
    Write-Host $plan.Text
}

Write-Host ''
if (-not $offline) {
    Write-Host 'Leave the PC alone until the series ends: the game starts and closes by itself, pass after pass.' -ForegroundColor White
}
$pyArgs = @($python | Select-Object -Skip 1) + @('-I', $tool, $specFile) + @($pass)
& $python[0] @pyArgs
exit $LASTEXITCODE
