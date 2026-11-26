param([Parameter(Mandatory = $true)][string]$PackageDir)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'invoke-release-test.ps1')
$repo = Split-Path $PSScriptRoot -Parent
foreach ($mode in @('absent', 'full', 'text-only', 'drag-only', 'late-add', 'late-remove', 'cold-generated',
                    'text-name-case', 'drag-extension-case')) {
    $assets = @{}
    $assets['mode.txt'] = [Text.Encoding]::ASCII.GetBytes($mode)
    $assets['generation.txt'] = [Text.Encoding]::ASCII.GetBytes('old')
    $omit = $mode -ne 'full' -and $mode -ne 'late-remove'
    if ($mode -eq 'cold-generated') {
        $assets['../Lumi/generate.lua'] = [Text.Encoding]::ASCII.GetBytes(@'
local file = assert(io.open(wag.install_root .. "/Luminosa/Project/a_generated.lua", "wb"))
assert(file:write('_G.layer_generated = "before-project"'))
assert(file:close())
'@)
    }
    foreach ($name in @('drag_pause', 'text')) {
        if ($mode -eq 'late-add' -or ($mode -eq 'text-only' -and $name -eq 'text') -or
            ($mode -eq 'drag-only' -and $name -eq 'drag_pause')) {
            $assets["../Lumi/Basic/$name.lua"] = [IO.File]::ReadAllBytes((Join-Path $repo "runtime/Luminosa/Lumi/Basic/$name.lua"))
        }
    }
    if ($mode -eq 'text-name-case') {
        $assets['../Lumi/Basic/Text.lua'] = [IO.File]::ReadAllBytes((Join-Path $PackageDir 'Luminosa/Lumi/Basic/text.lua'))
    } elseif ($mode -eq 'drag-extension-case') {
        $assets['../Lumi/Basic/drag_pause.LUA'] = [IO.File]::ReadAllBytes((Join-Path $PackageDir 'Luminosa/Lumi/Basic/drag_pause.lua'))
    }
    $run = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture 'layer_optional.lua' -Assets $assets `
        -OmitLumi:$omit -ExplicitRoot -ControlSnapshots @('layer_ready.json', 'layer_frame.json', 'reload_status.json')
    if (@($run.Lines -cmatch '^\[L[234]\]').Count) { throw "Unexpected diagnostic in $mode" }
    foreach ($receipt in @("old init $mode", "new init $mode", "new frame $mode")) {
        if (@($run.Lines | Where-Object { $_.EndsWith("layer-optional $receipt") }).Count -ne 1) {
            throw "Missing or repeated receipt: $receipt"
        }
    }
    $ready = $run.DebugFiles['layer_ready.json'] | ConvertFrom-Json
    foreach ($name in @('layer_frame.json', 'reload_status.json')) {
        $status = $run.DebugFiles[$name] | ConvertFrom-Json
        if ($ready.phase -cne 'ready' -or $status.phase -cne 'committed' -or
            $status.reload_id -ne 1 -or $ready.reload_id -ne 1 -or
            $status.session -cne $ready.session -or $status.total_errors -ne 0) {
            throw "Wrong reload attempt in $mode"
        }
    }
    Write-Host "PASS layer-optional $mode cold -> ready -> new frame"
}
foreach ($name in @('drag_pause', 'text')) {
    $assets = @{}
    $marker = "layer-optional broken-$name"
    $assets["../Lumi/Basic/$name.lua"] = [Text.Encoding]::ASCII.GetBytes("error('$marker')")
    $failure = $null
    try {
        $null = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture 'layer_optional.lua' -Assets $assets -OmitLumi
    } catch { $failure = $_.Exception.Message }
    if (-not $failure -or -not $failure.Contains($marker) -or $failure -notmatch '\[L4\]') {
        throw "Present optional module did not propagate its original failure: $name : $failure"
    }
    Write-Host "PASS layer-optional $name execution failure propagates"
}
foreach ($name in @('drag_pause', 'text')) {
    $mode = "hot-broken-$name"
    $run = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture 'layer_optional.lua' -ExplicitRoot `
        -Assets @{
            'mode.txt' = [Text.Encoding]::ASCII.GetBytes($mode)
            'generation.txt' = [Text.Encoding]::ASCII.GetBytes('old')
        } -ControlSnapshots @('layer_ready.json', 'layer_frame.json', 'reload_status.json')
    foreach ($file in @('layer_ready.json', 'reload_status.json')) {
        if (-not $run.DebugFiles[$file]) { throw "Missing $mode receipt: $file" }
    }
    $ready = $run.DebugFiles['layer_ready.json'] | ConvertFrom-Json
    $failed = $run.DebugFiles['reload_status.json'] | ConvertFrom-Json
    foreach ($status in @($ready, $failed)) {
        if ($status.scope -cne 'scripts' -or $status.reload_id -ne 1 -or
            $status.session -isnot [string] -or $status.session -cne $ready.session -or
            $status.total_errors -ne 0 -or @($status.errors).Count -ne 0 -or $status.truncated -ne $false) {
            throw "Wrong $mode attempt: $($status | ConvertTo-Json -Compress)"
        }
    }
    if ($ready.phase -cne 'ready' -or $ready.old_state_usable -ne $true -or
        $failed.phase -cne 'runtime_failed' -or $failed.old_state_usable -ne $false -or
        $run.DebugFiles.ContainsKey('layer_frame.json')) {
        throw "Expected $mode ready -> runtime_failed without a new frame"
    }
    $diagnostics = @($run.Lines -cmatch '^\[L[234]\]' -creplace '^\[L2\]\[[^]]+\]', '[L2]')
    $expectedDiagnostics = @(
        '[L2][script] 缓存脚本执行失败（@Luminosa/WagLib/init.lua）'
        '[L2][reload] 提交失败：新状态引导脚本执行失败'
    )
    if (($diagnostics -join "`n") -cne ($expectedDiagnostics -join "`n")) {
        throw "Unexpected $mode diagnostics: $($diagnostics -join ' -> ')"
    }
    $originalErrors = @($run.Lines |
        Where-Object { $_ -cmatch '^\[L1\]\[[^]]+\]\[script\] 缓存脚本失败的 Lua 原文（' } |
        ForEach-Object { $_ -creplace '^\[L1\]\[[^]]+\]\[script\] ', '' })
    $expectedOriginal = "缓存脚本失败的 Lua 原文（Luminosa/Lumi/Basic/${name}.lua:2: layer-optional hot error $name）"
    if ($originalErrors.Count -ne 1 -or $originalErrors[0] -cne $expectedOriginal) {
        throw "Wrong $mode original error (path, line or marker). Expected: $expectedOriginal; observed: $($originalErrors -join ' -> ')"
    }
    $receipts = @($run.Lines -cmatch '^\[L1\]\[[^]]+\]\[script\] layer-optional ' `
        -creplace '^\[L1\]\[[^]]+\]\[script\] layer-optional ', '')
    $expectedReceipts = @("old init $mode", "old ready $mode", "hot failure executing $name")
    if (($receipts -join "`n") -cne ($expectedReceipts -join "`n") -or
        @($run.Lines -cmatch '\[reload\] reload scripts 已提交$').Count) {
        throw "Unexpected $mode execution: $($receipts -join ' -> ')"
    }
    Write-Host "PASS layer-optional $mode ready -> runtime_failed, no new frame"
}
$run = Invoke-ReleaseTest -PackageDir $PackageDir -NativeReload -OmitLumi `
    -ExplicitRoot -ControlSnapshots @('reload_status.json')
$status = $run.DebugFiles['reload_status.json'] | ConvertFrom-Json
if ($status.phase -cne 'committed' -or $status.reload_id -ne 1 -or
    $status.total_errors -ne 0 -or @($run.Lines -cmatch '^\[L[234]\]').Count) {
    throw 'No-layer native reload failed'
}
Write-Host 'PASS layer-optional no Lumi/Nosa/Project cold and native reload'
