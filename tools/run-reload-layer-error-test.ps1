param([Parameter(Mandatory = $true)][string]$PackageDir)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'invoke-release-test.ps1')

$assets = @{
    'generation.txt' = 'old'
    'a_fail.lua' = @'
local file = assert(io.open(wag.install_root .. "/Luminosa/Project/generation.txt", "rb"))
local generation = assert(file:read("*a"))
assert(file:close())
assert(generation == "old" or generation == "new")
_G.layer_error_entered = generation
if generation == "new" then error("reload-layer injected module failure") end
_G.layer_error_completed = generation
'@
    'b_after.lua' = @'
assert(layer_error_entered == "old" or layer_error_entered == "new", "previous module did not start")
assert(layer_error_completed == (layer_error_entered == "old" and "old" or nil), "wrong previous module completion")
_G.layer_error_after = layer_error_entered
wag.log.info("reload-layer after " .. layer_error_after)
'@
}
foreach ($name in @($assets.Keys)) {
    $assets[$name] = [Text.Encoding]::ASCII.GetBytes($assets[$name])
}
$run = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture 'reload_layer_error.lua' -Assets $assets `
    -ControlSnapshots @('layer_ready.json', 'layer_new_frame.json', 'reload_status.json')

$ready = $run.DebugFiles['layer_ready.json'] | ConvertFrom-Json
$frame = $run.DebugFiles['layer_new_frame.json'] | ConvertFrom-Json
$final = $run.DebugFiles['reload_status.json'] | ConvertFrom-Json
foreach ($status in @($ready, $frame, $final)) {
    if ($status.scope -cne 'scripts' -or $status.reload_id -ne 1 -or
        $status.session -isnot [string] -or $status.session -cne $ready.session -or
        $status.total_errors -ne 0 -or @($status.errors).Count -ne 0 -or $status.truncated -ne $false) {
        throw "Unexpected reload attempt: $($status | ConvertTo-Json -Compress)"
    }
}
if ($ready.phase -cne 'ready' -or $ready.old_state_usable -ne $true -or
    $frame.phase -cne 'committed' -or $frame.old_state_usable -ne $false -or
    $final.phase -cne 'committed' -or $final.old_state_usable -ne $false) {
    throw 'Expected ready -> committed with a committed status captured by the new Main frame.'
}

$diagnostic = '模块装载失败：Project.a_fail（层=Project 原因=Luminosa/Project/a_fail.lua:6: reload-layer injected module failure）'
$allowed = '^\[L2\]\[[^]]+\]\[script\] ' + [regex]::Escape($diagnostic) + '$'
$observed = @(foreach ($line in $run.Lines) {
    if ($line -cmatch '^\[L1\]\[[^]]+\]\[script\] reload-layer (.*)$') {
        $Matches[1]
    } elseif ($line -cmatch '^\[L[234]\]') {
        if ($line -cnotmatch $allowed) { throw "Unexpected diagnostic: $line" }
        'expected module L2'
    }
})
$expected = @(
    'after old'
    'old init'
    'old queued'
    'old ready; sidecar new'
    'expected module L2'
    'after new'
    'new init; failed module incomplete; later module ran'
    'new frame'
)
if (($observed -join "`n") -cne ($expected -join "`n")) {
    throw "Layer error receipts differ.`nExpected: $($expected -join ' -> ')`nObserved: $($observed -join ' -> ')"
}
Write-Host "PASS reload-layer-error (LuaWAG $($run.Version), engine exit=$($run.ExitCode))"
Write-Host "  $($observed -join ' -> ')"
