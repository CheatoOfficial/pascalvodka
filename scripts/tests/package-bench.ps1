# Run with Windows PowerShell. Checks scripts\package-bench.ps1 and the bench\ part of
# scripts\build-release.ps1 on fixtures: no cargo, DXC, pnpm, NSIS or game.
$ErrorActionPreference = 'Stop'
$temp = Join-Path ([IO.Path]::GetTempPath()) ('vodka-bench-package-' + [guid]::NewGuid().ToString('N'))
$fork = Join-Path $temp 'fork'
$bench = Join-Path $temp 'vodka-bench'
$here = (Get-Item -LiteralPath (Join-Path $PSScriptRoot '..\..')).FullName
$packager = Join-Path $fork 'scripts\package-bench.ps1'
$oldRepoVar = $env:VODKA_BENCH_REPO
Remove-Item -LiteralPath Env:VODKA_BENCH_REPO -ErrorAction SilentlyContinue

function Set-File([string]$Path, [string]$Content) {
    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($Path))
    [IO.File]::WriteAllText($Path, $Content)
}
function Invoke-Quiet([string]$Dir) {
    # git in a fixture, its stderr chatter kept out of Windows PowerShell's error stream
    $ErrorActionPreference = 'Continue'
    & git.exe -C $Dir -c user.name=fixture -c user.email=fixture@example.invalid -c core.autocrlf=false @args 2>&1 | Out-Null
    if ($LASTEXITCODE) { throw "git $($args -join ' ') failed in $Dir" }
}
function Set-Exe([byte[]]$Bytes) {
    $exe = Join-Path $bench 'dist\vodka-bench.exe'
    [void][IO.Directory]::CreateDirectory((Split-Path -Parent $exe))
    [IO.File]::WriteAllBytes($exe, $Bytes)
    $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $exe).Hash.ToLowerInvariant()
    Set-File (Join-Path $bench 'dist\SHA256SUMS') "$hash  vodka-bench.exe`n"
    $hash
}
function Assert-Refused([string]$Pattern, [scriptblock]$Run) {
    try { & $Run } catch {
        if ($_.Exception.Message -notmatch $Pattern) { throw "Expected '$Pattern', got: $($_.Exception.Message)" }
        return
    }
    throw "Expected a refusal matching '$Pattern'."
}

try {
    # A vodka-bench checkout with a published commit (a local bare repository stands for GitHub).
    foreach ($f in 'tools\vodka_series.py', 'tools\vodka_rapport.py', 'tools\calme.json', 'paths\standard.json',
        'paths\vodka-complet.json', 'docs\reglages-a-essayer.md', 'LICENSE', 'NOTICE', 'app\src-tauri\src\main.rs', 'Cargo.toml') {
        Set-File (Join-Path $bench $f) "fixture $f"
    }
    Set-File (Join-Path $bench '.gitignore') "dist/`n"
    Invoke-Quiet $temp init --quiet --bare (Join-Path $temp 'published.git')
    Invoke-Quiet $bench init --quiet
    Invoke-Quiet $bench add -A
    Invoke-Quiet $bench commit --quiet -m fixture
    Invoke-Quiet $bench remote add origin (Join-Path $temp 'published.git')
    Invoke-Quiet $bench push --quiet origin HEAD:refs/heads/master
    $commit = (& git.exe -C $bench rev-parse HEAD).Trim()
    $hash = Set-Exe ([Text.Encoding]::ASCII.GetBytes('MZ fixture exe, /cargo/registry/src/x.rs'))

    # This repository's packaging scripts and bench\ folder.
    foreach ($f in 'scripts\package-bench.ps1', 'scripts\build-release.ps1') {
        Set-File (Join-Path $fork $f) ([IO.File]::ReadAllText((Join-Path $here $f)))
    }
    Copy-Item -LiteralPath (Join-Path $here 'bench') -Destination (Join-Path $fork 'bench') -Recurse
    $series = @(Get-ChildItem -LiteralPath (Join-Path $here 'bench\series') -Filter '*.json' | ForEach-Object { "bench/series/$($_.Name)" })

    # 1. The list, then an install: every file, SOURCE.txt naming the commit and the public repository.
    $names = @(& $packager -BenchRepo $bench -ListOnly)
    $want = @('bench/vodka-bench.exe', 'bench/tools/vodka_series.py', 'bench/tools/vodka_rapport.py', 'bench/tools/calme.json',
        'bench/paths/standard.json', 'bench/paths/vodka-complet.json', 'bench/docs/reglages-a-essayer.md', 'bench/LICENSE', 'bench/NOTICE',
        'bench/Run-Bench.cmd', 'bench/run-series.ps1', 'bench/README.md') + $series + @('bench/SOURCE.txt')
    if (Compare-Object $want $names) { throw "Unexpected list: $($names -join ', ')" }
    $install = Join-Path $temp 'install'
    $written = @(& $packager -BenchRepo $bench -Destination $install)
    if (Compare-Object $want $written) { throw "Unexpected files written: $($written -join ', ')" }
    foreach ($n in $want) { if (-not (Test-Path -LiteralPath (Join-Path $install $n) -PathType Leaf)) { throw "Missing $n" } }
    $source = [IO.File]::ReadAllText((Join-Path $install 'bench\SOURCE.txt'))
    foreach ($s in "https://github.com/vp-fraps/vodka-bench/tree/$commit", "SHA-256: $hash", 'published branch') {
        if (-not $source.Contains($s)) { throw "SOURCE.txt lacks '$s':`n$source" }
    }

    # The ready series run the complete scenario, every view, at least 3 passes a configuration.
    foreach ($f in Get-ChildItem -LiteralPath (Join-Path $here 'bench\series') -Filter '*.json') {
        $s = Get-Content -LiteralPath $f.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($s.scenario -ne 'vodka-complet' -or $s.short -ne $false) { throw "$($f.Name): not the complete scenario on all views." }
        if (@($s.configs).Count -gt 1 -and $s.repeats -lt 3) { throw "$($f.Name): fewer than 3 passes a configuration." }
        $controls = @($s.configs | Where-Object { $_.name -ne $s.base -and -not @($_.env.PSObject.Properties).Count -and -not $_.settings_set })
        if (@($s.configs).Count -gt 1 -and -not $controls) { throw "$($f.Name): no control (the base again)." }
    }

    # 2. Refusals: a series whose scenario's shot list is not packaged, a machine path in the exe, an
    #    exe its release script did not write, an exe older than its source, uncommitted changes, an
    #    unpublished commit.
    $odd = Join-Path $fork 'bench\series\odd.json'
    Set-File $odd '{"name": "odd", "scenario": "vodka-elsewhere"}'
    Assert-Refused 'is not packaged' { & $packager -BenchRepo $bench -ListOnly }
    Remove-Item -LiteralPath $odd
    $null = Set-Exe ([Text.Encoding]::ASCII.GetBytes("MZ $($env:USERPROFILE)\.cargo\registry\src\x.rs"))
    Assert-Refused 'path of this machine' { & $packager -BenchRepo $bench -ListOnly }
    $null = Set-Exe ([Text.Encoding]::Unicode.GetBytes("MZ $($env:USERPROFILE.ToUpperInvariant())"))
    Assert-Refused 'path of this machine' { & $packager -BenchRepo $bench -ListOnly }
    $hash = Set-Exe ([Text.Encoding]::ASCII.GetBytes('MZ fixture exe'))
    Set-File (Join-Path $bench 'dist\SHA256SUMS') "$('0' * 64)  vodka-bench.exe`n"
    Assert-Refused 'not the one its release script wrote' { & $packager -BenchRepo $bench -ListOnly }
    $hash = Set-Exe ([Text.Encoding]::ASCII.GetBytes('MZ fixture exe'))
    [IO.File]::SetLastWriteTimeUtc((Join-Path $bench 'dist\vodka-bench.exe'), [DateTime]::UtcNow.AddDays(-2))
    Assert-Refused 'older than the last change' { & $packager -BenchRepo $bench -ListOnly }
    $hash = Set-Exe ([Text.Encoding]::ASCII.GetBytes('MZ fixture exe'))
    Set-File (Join-Path $bench 'tools\vodka_series.py') 'changed'
    Assert-Refused 'uncommitted changes' { & $packager -BenchRepo $bench -ListOnly }
    Invoke-Quiet $bench commit --quiet -am 'local change'
    $hash = Set-Exe ([Text.Encoding]::ASCII.GetBytes('MZ fixture exe, local'))
    Assert-Refused 'on no pushed branch' { & $packager -BenchRepo $bench -ListOnly }
    $null = & $packager -BenchRepo $bench -Destination $install -AllowUnpublished
    if (-not [IO.File]::ReadAllText((Join-Path $install 'bench\SOURCE.txt')).Contains('NOT PUBLISHED YET')) { throw 'SOURCE.txt hides an unpublished commit.' }
    Invoke-Quiet $bench push --quiet origin HEAD:refs/heads/master
    $hash = Set-Exe ([Text.Encoding]::ASCII.GetBytes('MZ fixture exe, published'))

    # 3. The release zip: bench\ inside with -BenchRepo, none without it.
    $text = @{
        'LICENSE' = 'fixture'; 'README.md' = 'fixture'; 'CREDITS.md' = 'fixture'; 'CHANGELOG.md' = "## 1.2.3 - Example`n"
        'Run-Pascal.cmd' = 'fixture'; 'Install.cmd' = 'fixture'; 'ambient-live.txt' = 'fixture'; 'ambient-live-defaut.txt' = 'fixture'
        'scripts\get-runtimes.ps1' = 'fixture'; 'scripts\check-install.ps1' = 'fixture'; 'scripts\import-game.ps1' = 'fixture'
        'scripts\install.ps1' = 'fixture'; 'scripts\bench.ps1' = 'fixture'; 'crates\larp-gpu\d3d12ma\LICENSE.txt' = 'fixture'; 'crates\larp-gpu\d3d12ma\NOTICES.txt' = 'fixture'
        'crates\larp-ultrawide\CREDITS.txt' = 'fixture'; 'third-party\meshemu\d3d12.dll' = 'fixture'
        'third-party\agility\D3D12Core.dll' = 'fixture'; 'third-party\agility\d3d12SDKLayers.dll' = 'fixture'
        'third-party\agility\README.md' = 'fixture'; 'third-party\meshemu\meshemu\tools\meshemu-conv.exe' = 'fixture'
        'third-party\meshemu\meshemu\tools\dxcompiler.dll' = 'fixture'; 'third-party\meshemu\meshemu\tools\meshemu-conv-licenses.txt' = 'fixture'
        'crates\larp-gpu\src\shader_replace.rs' = 'const RETIRED: &[&str] = &["aaaaaaaaaaaaaaaa.pixel"];'
        'shaders\replace\bbbbbbbbbbbbbbbb.compute.hlsl' = 'fixture'
        'launcher\src-tauri\Cargo.toml' = "[package]`nname = ""larp-launcher""`nversion = ""1.2.3""`n"
        'launcher\src-tauri\Cargo.lock' = "version = 4`n[[package]]`nname = ""larp-launcher""`nversion = ""1.2.3""`n"
        'launcher\src-tauri\tauri.conf.json' = '{"version":"1.2.3"}'; 'launcher\package.json' = '{"version":"1.2.3"}'
        '.gitignore' = "/target/`n/dist/`n"
    }
    foreach ($k in $text.Keys) { Set-File (Join-Path $fork $k) $text[$k] }
    Invoke-Quiet $fork init --quiet
    Invoke-Quiet $fork add -A
    Invoke-Quiet $fork commit --quiet -m fixture
    $forkCommit = (& git.exe -C $fork rev-parse HEAD).Trim()
    $id = "VODKA-BUILD-ID:$($forkCommit.Substring(0, 12))-20260101000000;"
    $target = Join-Path $fork 'target'
    Set-File (Join-Path $target 'x86_64-pc-windows-msvc\release\vodka.exe') $id
    Set-File (Join-Path $target 'launcher\release\larp-launcher.exe') $id
    Set-File (Join-Path $target 'shader-replace\bbbbbbbbbbbbbbbb.compute.dxil') ('0' * 32)
    $build = Join-Path $fork 'scripts\build-release.ps1'
    & $build -TargetDir $target -SkipBuild -SkipInstaller -BenchRepo $bench
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = Join-Path $fork 'dist\vodka-win64.zip'
    $archive = [IO.Compression.ZipFile]::OpenRead($zip)
    try {
        $inZip = @($archive.Entries.FullName -like 'bench/*')
        if (Compare-Object $want $inZip) { throw "Unexpected bench files in the zip: $($inZip -join ', ')" }
        $ms = New-Object IO.MemoryStream
        $st = $archive.GetEntry('bench/vodka-bench.exe').Open()
        try { $st.CopyTo($ms) } finally { $st.Dispose() }
        $zipped = -join ([Security.Cryptography.SHA256]::Create().ComputeHash($ms.ToArray()) | ForEach-Object { $_.ToString('x2') })
        if ($zipped -ne $hash) { throw 'The zipped vodka-bench.exe is not the checked one.' }
    } finally { $archive.Dispose() }
    # (a release folder holding files the next package does not list is refused: start from none)
    Remove-Item -LiteralPath (Join-Path $fork 'dist\vodka-win64') -Recurse -Force
    & $build -TargetDir $target -SkipBuild -SkipInstaller
    $archive = [IO.Compression.ZipFile]::OpenRead($zip)
    try { if (@($archive.Entries.FullName -like 'bench/*')) { throw 'A package without -BenchRepo has bench\.' } } finally { $archive.Dispose() }
    Assert-Refused 'No vodka-bench checkout' { & $build -TargetDir $target -SkipBuild -SkipInstaller -BenchRepo (Join-Path $temp 'missing') }
    Write-Host 'Bench packaging checks passed.'
} finally {
    if ($null -ne $oldRepoVar) { $env:VODKA_BENCH_REPO = $oldRepoVar }
    if ((Test-Path -LiteralPath $temp) -and $temp.StartsWith([IO.Path]::GetTempPath(), [StringComparison]::OrdinalIgnoreCase)) {
        Remove-Item -LiteralPath $temp -Recurse -Force
    }
}
