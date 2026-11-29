param(
    [Parameter(Mandatory = $true)][string]$BuildDir,
    [ValidateRange(1, 100)][int]$Rounds = 1
)

$ErrorActionPreference = "Stop"
$build = (Resolve-Path -LiteralPath $BuildDir).ProviderPath
$cache = Get-Content -LiteralPath (Join-Path $build "CMakeCache.txt") -Encoding UTF8
if ($cache -cnotcontains "CMAKE_BUILD_TYPE:STRING=Release") {
    throw "Expected a Windows Release build in $build"
}
$cmake = ($cache -cmatch '^CMAKE_COMMAND:INTERNAL=') -replace '^.*?=', ''
$bench = Join-Path $build "bench"
$probes = Join-Path $build "tests"

# Use the compiler and DLLs from this build, including in fresh child processes.
$compiler = ($cache -cmatch '^CMAKE_CXX_COMPILER:[^=]+=') -replace '^.*?=', ''
$savedPath = $env:PATH
try {
    $env:PATH = "$(Split-Path -Parent $compiler);$savedPath"
    $targets = @('LuaWAG', 'wag_deploy_runtime', 'pool_check', 'hit_check', 'collide_check', 'broad_equivalence_check', 'rng_contract',
        'input_batch_inject', 'focus_input_inject', 'reload_window_inject', 'audio_pcm_reclaim', 'draw_contract', 'reload_preflight_gc')
    & "$cmake" --build $build --parallel 4 --target @targets
    if ($LASTEXITCODE -ne 0) { throw "Release build failed (exit=$LASTEXITCODE)." }

    # A build can regenerate CMakeCache when the upstream version changes.
    $cache = Get-Content -LiteralPath (Join-Path $build 'CMakeCache.txt') -Encoding UTF8
    $version = ($cache -cmatch '^CMAKE_PROJECT_VERSION:STATIC=') -replace '^.*?=', ''
    $package = Join-Path $build "bin/LuaWAG-Luminosa-ver$version"
    $actual = (Get-Item -LiteralPath (Join-Path $package 'LuaWAG.exe')).VersionInfo.ProductVersion
    if ($actual -cne $version) { throw "Expected LuaWAG $version; found $actual in $package" }
    $env:PATH = "$package;$env:PATH"

    for ($round = 1; $round -le $Rounds; ++$round) {
        Write-Host "Stage 1 contracts, round $round/$Rounds"
        & "$cmake" --build $build --target check_pool check_collision
        if ($LASTEXITCODE -ne 0) { throw "Native pool/collision checks failed (exit=$LASTEXITCODE)." }
        Push-Location -LiteralPath (Join-Path $bench 'pool_check_run')
        try {
            foreach ($name in @('hit_check', 'broad_equivalence_check', 'rng_contract')) {
                & (Join-Path $bench "$name.exe")
                if ($LASTEXITCODE -ne 0) { throw "$name failed (exit=$LASTEXITCODE)." }
            }
        } finally { Pop-Location }

        foreach ($name in @('collision-contract', 'container-batch', 'rng-contract', 'frame-del',
                'normal-exit', 'seedgame-replay', 'audio-ownership', 'audio-pcm', 'resource-contract')) {
            & (Join-Path $PSScriptRoot "run-$name-test.ps1") -PackageDir $package
        }
        foreach ($name in @('input-batch', 'focus-input', 'reload-window')) {
            $dll = Join-Path $probes (($name -replace '-', '_') + '_inject.dll')
            & (Join-Path $PSScriptRoot "run-$name-test.ps1") -PackageDir $package -InjectorDll $dll
        }
        & (Join-Path $PSScriptRoot 'run-reload-inputs-test.ps1') -PackageDir $package
        & (Join-Path $PSScriptRoot 'run-reload-inputs-test.ps1') -PackageDir $package -ExplicitRoot
        & (Join-Path $PSScriptRoot 'run-reload-inputs-test.ps1') -PackageDir $package -GcRejected
        & (Join-Path $PSScriptRoot 'run-reload-inputs-test.ps1') -PackageDir $package -NativeOnly -ExplicitRoot
        & (Join-Path $PSScriptRoot 'run-reload-bootstrap-case-test.ps1') -PackageDir $package
        & (Join-Path $PSScriptRoot 'run-reload-path-aliases-test.ps1') -PackageDir $package
        & (Join-Path $PSScriptRoot 'run-reload-layer-error-test.ps1') -PackageDir $package
        & (Join-Path $PSScriptRoot 'run-layer-optional-test.ps1') -PackageDir $package
        & (Join-Path (Split-Path -Parent $compiler) 'luajit.exe') (Join-Path $PSScriptRoot '../tests/optional_require.lua')
        if ($LASTEXITCODE -ne 0) { throw 'Optional require semantics failed.' }
        & (Join-Path $PSScriptRoot 'run-reload-collision-generation-test.ps1') -PackageDir $package
        & (Join-Path $PSScriptRoot 'run-reload-init-pause-test.ps1') -PackageDir $package
        & (Join-Path $PSScriptRoot 'run-reload-sleep-test.ps1') -PackageDir $package -InjectorDll (Join-Path $probes 'input_batch_inject.dll')
        & (Join-Path $PSScriptRoot 'run-reload-preflight-gc-test.ps1') -PackageDir $package -ProbeExe (Join-Path $probes 'reload_preflight_gc.exe')
        & (Join-Path $PSScriptRoot 'run-display-contract-test.ps1') -PackageDir $package -InjectorDll (Join-Path $probes 'input_batch_inject.dll') -Borderless
        foreach ($probe in @('audio_pcm_reclaim', 'draw_contract')) {
            $name = $probe -replace '_', '-'
            & (Join-Path $PSScriptRoot "run-$name-test.ps1") -PackageDir $package -ProbeExe (Join-Path $probes "$probe.exe")
        }
        Write-Host "PASS stage1-contracts round $round/$Rounds (LuaWAG $version)"
    }
} finally { $env:PATH = $savedPath }
