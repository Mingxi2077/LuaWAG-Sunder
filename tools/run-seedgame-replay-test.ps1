param(
    [Parameter(Mandatory = $true)]
    [string]$PackageDir,
    [string]$LuaJit
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot 'test-audio-wav.ps1')
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).ProviderPath
$fixture = Join-Path $root 'tests/seedgame_replay.lua'
$frameLineFixture = Join-Path $root 'tests/seedgame_frame_lines.lua'
$package = (Resolve-Path -LiteralPath $PackageDir).ProviderPath
if (-not $LuaJit) {
    $cli = Get-Command luajit.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cli) { $LuaJit = $cli.Source }
    else {
        # A direct invocation need not have the build's UCRT64 bin on PATH.
        $cache = Join-Path $package '../../CMakeCache.txt'
        if (Test-Path -LiteralPath $cache) {
            $inc = Get-Content -LiteralPath $cache -Encoding UTF8 | Select-String '^WAG_LUAJIT_INCLUDE_DIR:PATH=(.+)$'
            if ($inc) { $LuaJit = Join-Path $inc.Matches[0].Groups[1].Value '../bin/luajit.exe' }
        }
    }
}
if (-not $LuaJit -or -not (Test-Path -LiteralPath $LuaJit -PathType Leaf)) { throw 'Set -LuaJit to luajit.exe or put it on PATH.' }
$LuaJit = (Resolve-Path -LiteralPath $LuaJit).ProviderPath
function Invoke-ReplayCheck([string[]]$Arguments, [string]$Expected) {
    $output = @(& $LuaJit $fixture @Arguments)
    if ($LASTEXITCODE -ne 0 -or @($output -ceq $Expected).Count -ne 1) {
        throw "SeedGame $($Arguments[0]) failed (exit=$LASTEXITCODE):`n$($output -join "`n")"
    }
    Write-Host $Expected
}
$engine = Get-Item -LiteralPath (Join-Path $package "LuaWAG.exe")
$version = $engine.VersionInfo.ProductVersion
$runName = "luawag-seedgame-" + [guid]::NewGuid().ToString("N")
$runDir = (New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) $runName)).FullName

try {
    $luminosa = Join-Path $runDir "Luminosa"
    $project = Join-Path $luminosa "Project"
    $scratch = Join-Path $runDir 'format'
    $null = New-Item -ItemType Directory -Path $scratch, (Join-Path $runDir 'debug'), (Join-Path $project 'audio')
    Push-Location -LiteralPath $root
    try {
        $frameLineOutput = @(& $LuaJit $frameLineFixture)
        if ($LASTEXITCODE -ne 0 -or
            @($frameLineOutput -ceq 'PASS SeedGame frame-line ownership and deferred transitions').Count -ne 1) {
            throw "SeedGame frame-line contract failed (exit=$LASTEXITCODE):`n$($frameLineOutput -join "`n")"
        }
        Write-Host 'PASS SeedGame frame-line ownership and deferred transitions'
        Invoke-ReplayCheck @('--format', $scratch) 'PASS SeedGame replay format: 2 rows, 4 grains'
        Invoke-ReplayCheck @('--pause-quad') 'PASS SeedGame pause and replay_pause background: 901x507 frame, 400x300 viewport'
    } finally { Pop-Location }

    Copy-Item -LiteralPath $engine.FullName -Destination $runDir
    Get-ChildItem -LiteralPath $package -File -Filter '*.dll' | Copy-Item -Destination $runDir
    foreach ($lib in 'WagLib', 'Lumi/Basic') {
        $dest = New-Item -ItemType Directory -Path (Join-Path $luminosa $lib)
        Get-ChildItem -LiteralPath (Join-Path $package "Luminosa/$lib") -File -Filter '*.lua' | Copy-Item -Destination $dest.FullName
    }
    $example = Join-Path $root 'Projects/SeedGame'
    Get-ChildItem -LiteralPath $example -File -Filter '*.lua' | Copy-Item -Destination $project
    $shaders = New-Item -ItemType Directory -Path (Join-Path $project 'shaders')
    Get-ChildItem -LiteralPath (Join-Path $example 'shaders') -File -Filter '*.glsl' | Copy-Item -Destination $shaders.FullName
    Copy-Item -LiteralPath $fixture -Destination (Join-Path $project 'zz_seedgame_replay.lua')

    # Synthetic fixture, not example media. Regenerate from the repository root:
    # ffmpeg -f lavfi -i sine=frequency=440:sample_rate=44100:duration=0.1 -ac 2 -c:a libvorbis -q:a 0 -fflags +bitexact -flags:a +bitexact -map_metadata -1 tests/seedgame-tone.ogg
    Copy-Item -LiteralPath (Join-Path $root 'tests/seedgame-tone.ogg') -Destination (Join-Path $project 'audio/game.ogg')
    $wav = New-TestWav 1024 1024
    foreach ($se in 'se_cancel00.wav', 'se_ch02.wav', 'se_bonus.wav') {
        [IO.File]::WriteAllBytes((Join-Path $project "audio/$se"), $wav)
    }
    $font = Join-Path $env:WINDIR 'Fonts/simhei.ttf'
    if (-not (Test-Path -LiteralPath $font)) { $font = Join-Path $env:WINDIR 'Fonts/segoeui.ttf' }
    Copy-Item -LiteralPath $font -Destination (Join-Path $project '江西拙楷2.0.ttf')

    $start = [Diagnostics.ProcessStartInfo]::new()
    $start.FileName = Join-Path $runDir "LuaWAG.exe"
    $start.WorkingDirectory = $runDir
    $start.Arguments = "--non-interactive --no-focus-pause --control=debug"
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $process = [Diagnostics.Process]::Start($start)
    try {
        $timedOut = -not $process.WaitForExit(30000)
        if ($timedOut) {
            $process.Kill()
            $process.WaitForExit()
        }
        $exitCode = $process.ExitCode
    } finally {
        $process.Dispose()
    }

    $log = Join-Path $runDir "engine.log"
    $lines = @(if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log -Encoding UTF8 })
    $receipts = @(foreach ($line in $lines) {
        if ($line -cmatch '^\[L1\]\[[^]]+\]\[script\] seedgame-replay (.+)$') { $Matches[1] }
    })
    $expected = @(
        "recorded and saved five steps"
        "menu playback and resume matched five steps"
        "control start advanced step one in its command round"
        "control playback and resume matched five steps"
        "PASS"
    )
    $unexpected = @($lines -cmatch '^\[L[234]\]')
    if ($timedOut -or $exitCode -ne 0 -or $unexpected.Count -or
        ($receipts -join "`n") -cne ($expected -join "`n")) {
        $tail = ($lines | Select-Object -Last 15) -join "`n"
        throw "SeedGame replay regression (LuaWAG $version, exit=$exitCode, timeout=$timedOut).`n$($receipts -join "`n")`nUnexpected L2/L3/L4:`n$($unexpected -join "`n")`nLog tail:`n$tail"
    }
    Write-Host "PASS SeedGame replay (LuaWAG $version)"
    $receipts | ForEach-Object { Write-Host "  $_" }
} finally {
    Get-ChildItem -LiteralPath $runDir -Recurse -File -Force | ForEach-Object {
        Remove-Item -LiteralPath $_.FullName -Force
    }
    Get-ChildItem -LiteralPath $runDir -Recurse -Directory -Force |
        Sort-Object { $_.FullName.Length } -Descending | ForEach-Object {
            [IO.Directory]::Delete($_.FullName)
        }
    [IO.Directory]::Delete($runDir)
}
