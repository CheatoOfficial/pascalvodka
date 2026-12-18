<#
.SYNOPSIS
Puts vodka-bench into a package or an install folder, as <Destination>\bench\.
.DESCRIPTION
vodka-bench is a separate GPL-3.0-or-later program with its own repository. This script takes from a
vodka-bench checkout only what the package runs: dist\vodka-bench.exe (made by that checkout's
scripts\build-release.ps1, which removes the build machine's paths from the exe), the series tools
(tools\vodka_series.py, vodka_rapport.py, calme.json), the shot lists they read (paths\standard.json and
paths\vodka-complet.json, the complete scenario's 26 views; the exe holds its own copy of the paths),
the settings catalogue (docs\reglages-a-essayer.md), LICENSE and NOTICE. It adds this repository's
bench\ folder (Run-Bench.cmd, run-series.ps1, README.md, series\) and writes bench\SOURCE.txt: the
source repository, the exact commit, the exe's SHA-256.

The GPL lets the exe be shipped only with its source available. So the script refuses: a checkout
with uncommitted changes, a commit that is on no pushed branch (-AllowUnpublished for a local test
install, never for a release), an exe older than the last change to what it is built from, an exe
that does not match the checkout's dist\SHA256SUMS, and an exe that still names this machine's user
folder or cargo folder.
.PARAMETER BenchRepo
The vodka-bench checkout.
.PARAMETER Destination
The package or install folder: bench\ is written inside it. Existing files there are replaced.
.PARAMETER ListOnly
Checks everything and returns the files' package names (bench/...), copying nothing.
.PARAMETER SourceUrl
The public repository of that checkout, written into SOURCE.txt.
.PARAMETER AllowUnpublished
Accepts a commit that is not on a pushed branch (local test installs only: not for distribution).
.EXAMPLE
.\scripts\package-bench.ps1 -BenchRepo ..\vodka-bench -Destination C:\Games\PascalVODKA
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$BenchRepo,
    [string]$Destination,
    [switch]$ListOnly,
    [string]$SourceUrl = 'https://github.com/vp-fraps/vodka-bench',
    [switch]$AllowUnpublished
)

$ErrorActionPreference = 'Stop'
$repo = (Get-Item -LiteralPath (Join-Path $PSScriptRoot '..')).FullName
if (-not $ListOnly -and -not $Destination) { throw 'Give -Destination (or -ListOnly).' }
if (-not (Test-Path -LiteralPath $BenchRepo -PathType Container)) { throw "No vodka-bench checkout at '$BenchRepo'." }
$BenchRepo = (Resolve-Path -LiteralPath $BenchRepo).ProviderPath

function Invoke-Git {
    # (no 2>&1: Windows PowerShell turns a native command's stderr into an error under 'Stop')
    $out = & git -C $BenchRepo @args
    if ($LASTEXITCODE -ne 0) { throw "git $($args -join ' ') failed in '$BenchRepo'." }
    $out
}

# Files of the vodka-bench checkout (package name = checkout path), then this repository's bench\.
$fromBench = [ordered]@{
    'bench/vodka-bench.exe' = 'dist\vodka-bench.exe'
    'bench/tools/vodka_series.py' = 'tools\vodka_series.py'
    'bench/tools/vodka_rapport.py' = 'tools\vodka_rapport.py'
    'bench/tools/calme.json' = 'tools\calme.json'
    'bench/paths/standard.json' = 'paths\standard.json'
    'bench/paths/vodka-complet.json' = 'paths\vodka-complet.json'
    'bench/docs/reglages-a-essayer.md' = 'docs\reglages-a-essayer.md'
    'bench/LICENSE' = 'LICENSE'
    'bench/NOTICE' = 'NOTICE'
}
$fromHere = [ordered]@{
    'bench/Run-Bench.cmd' = 'bench\Run-Bench.cmd'
    'bench/run-series.ps1' = 'bench\run-series.ps1'
    'bench/README.md' = 'bench\README.md'
}
foreach ($f in Get-ChildItem -LiteralPath (Join-Path $repo 'bench\series') -Filter '*.json' -File | Sort-Object Name) {
    $fromHere['bench/series/' + $f.Name] = 'bench\series\' + $f.Name
}
foreach ($pair in @(@($BenchRepo, $fromBench), @($repo, $fromHere))) {
    foreach ($rel in $pair[1].Values) {
        if (-not (Test-Path -LiteralPath (Join-Path $pair[0] $rel) -PathType Leaf)) { throw "Missing '$(Join-Path $pair[0] $rel)'." }
    }
}
# Each ready series' scenario has its shot list in the package (the series tool and the report read it).
foreach ($f in Get-ChildItem -LiteralPath (Join-Path $repo 'bench\series') -Filter '*.json' -File) {
    $scenario = "$((Get-Content -LiteralPath $f.FullName -Raw -Encoding UTF8 | ConvertFrom-Json).scenario)".Trim()
    if (-not $scenario) { $scenario = 'standard' }
    if (-not $fromBench.Contains("bench/paths/$scenario.json")) {
        throw "bench\series\$($f.Name) runs the scenario '$scenario', whose shot list (paths\$scenario.json) is not packaged."
    }
}

# The exact source: a clean checkout, its commit on a pushed branch.
$commit = "$(Invoke-Git rev-parse HEAD)".Trim()
if ($commit -notmatch '^[0-9a-f]{40}$') { throw "Could not read the vodka-bench commit: $commit" }
$dirty = @(Invoke-Git status --porcelain=v1 --untracked-files=all)
if ($dirty) { throw "The vodka-bench checkout has uncommitted changes: the exe would have no published source.`n$($dirty -join "`n")" }
$pushed = @(Invoke-Git branch -r --contains $commit)
if (-not $pushed -and -not $AllowUnpublished) {
    throw "vodka-bench commit $($commit.Substring(0, 12)) is on no pushed branch: its source is not public, so the exe cannot ship (GPL). Push it first."
}

# The exe: built after the last change to its inputs, by that checkout's release script.
$exe = Join-Path $BenchRepo 'dist\vodka-bench.exe'
$inputs = @('app', 'crates', 'adapters', 'presets', 'paths', 'scenarios', 'schema', 'saves', 'maps', 'Cargo.toml', 'Cargo.lock')
$lastChange = [int64]"$(Invoke-Git log -1 --format=%ct HEAD '--' @inputs)".Trim()
$built = [DateTimeOffset]::new((Get-Item -LiteralPath $exe).LastWriteTimeUtc).ToUnixTimeSeconds()
if ($built -lt $lastChange) {
    throw "'$exe' is older than the last change to its source (commit time $lastChange): run scripts\build-release.ps1 in the vodka-bench checkout."
}
$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $exe).Hash.ToLowerInvariant()
$sums = Join-Path $BenchRepo 'dist\SHA256SUMS'
$listed = if (Test-Path -LiteralPath $sums) { [regex]::Match((Get-Content -LiteralPath $sums -Raw), '(?m)^([0-9a-f]{64})\s+vodka-bench\.exe\s*$').Groups[1].Value } else { '' }
if ($listed -ne $hash) {
    throw "'$exe' is not the one its release script wrote (dist\SHA256SUMS: '$listed', exe: $hash). Run scripts\build-release.ps1 in the vodka-bench checkout."
}
# No path of this machine inside (the user folder names its owner): ASCII and UTF-16, both slashes.
$bytes = [IO.File]::ReadAllBytes($exe)
$text = [Text.Encoding]::GetEncoding(28591).GetString($bytes).ToLowerInvariant()
$wide = [Text.Encoding]::Unicode.GetString($bytes).ToLowerInvariant()
$cargoHome = if ($env:CARGO_HOME) { $env:CARGO_HOME } elseif ($env:USERPROFILE) { Join-Path $env:USERPROFILE '.cargo' } else { $null }
foreach ($base in @($env:USERPROFILE, $cargoHome, $BenchRepo)) {
    if (-not $base -or $base.Length -lt 8) { continue }
    foreach ($form in @($base.ToLowerInvariant(), $base.ToLowerInvariant().Replace('\', '/'))) {
        if ($text.Contains($form) -or $wide.Contains($form)) {
            throw "'$exe' still contains a path of this machine ($form). Build it with the vodka-bench checkout's scripts\build-release.ps1."
        }
    }
}

$names = @($fromBench.Keys) + @($fromHere.Keys) + @('bench/SOURCE.txt')
if ($ListOnly) { return $names }

# Copy, then SOURCE.txt.
$Destination = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Destination)
foreach ($pair in @(@($BenchRepo, $fromBench), @($repo, $fromHere))) {
    foreach ($name in $pair[1].Keys) {
        $dest = Join-Path $Destination $name.Replace('/', '\')
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dest) | Out-Null
        Copy-Item -LiteralPath (Join-Path $pair[0] $pair[1][$name]) -Destination $dest -Force
    }
}
$copied = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $Destination 'bench\vodka-bench.exe')).Hash.ToLowerInvariant()
if ($copied -ne $hash) { throw 'The copied vodka-bench.exe differs from the one checked.' }
$published = if ($pushed) { "on the published branch(es): $((@($pushed) | ForEach-Object { "$_".Trim() }) -join ', ')" } else { 'NOT PUBLISHED YET: a local test install, not for distribution' }
$source = @(
    'vodka-bench, the benchmark in this folder (vodka-bench.exe and tools\), is free software under the'
    'GNU General Public License 3.0 or later: see LICENSE, and NOTICE for its authors and changes.'
    ''
    'Its complete source, for exactly this build:'
    "  $SourceUrl/tree/$commit"
    "  commit $commit ($published)"
    '  vodka-bench.exe was built from it by its scripts\build-release.ps1.'
    ''
    "vodka-bench.exe SHA-256: $hash"
)
[IO.File]::WriteAllLines((Join-Path $Destination 'bench\SOURCE.txt'), [string[]]$source, (New-Object Text.UTF8Encoding($false)))
Write-Host "bench\ written in $Destination ($($names.Count) files, vodka-bench $($commit.Substring(0, 12)), exe $($hash.Substring(0, 12)))."
return $names
