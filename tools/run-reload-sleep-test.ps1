param(
    [Parameter(Mandatory = $true)][string]$PackageDir,
    [Parameter(Mandatory = $true)][string]$InjectorDll
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'invoke-release-test.ps1')
$run = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture 'reload_sleep.lua' -Assets @{
    'input_batch_inject.dll' = [IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $InjectorDll).ProviderPath)
    'generation.txt' = [Text.Encoding]::ASCII.GetBytes('old')
} -ControlSnapshots @('sleep_ready.json', 'reload_status.json')
$timingPattern = '^\[L2\]\[[^]]+\]\[draw\] 快照图片加载耗时偏高（L2）（sleep-pixel \| [0-9]+\.[0-9]+ ms）$'
$unexpected = @($run.Lines | Where-Object { $_ -cmatch '^\[L[234]\]' -and $_ -cnotmatch $timingPattern })
if ($unexpected.Count) {
    throw "Reload sleep engine failure:`n$($run.Lines -join "`n")"
}
$ready = $run.DebugFiles['sleep_ready.json'] | ConvertFrom-Json
$final = $run.DebugFiles['reload_status.json'] | ConvertFrom-Json
if ($ready.scope -cne 'scripts' -or $ready.phase -cne 'ready' -or $ready.reload_id -ne 1 -or
    $ready.old_state_usable -ne $true -or $ready.total_errors -ne 0 -or
    $final.scope -cne 'scripts' -or $final.phase -cne 'committed' -or $final.reload_id -ne $ready.reload_id -or
    $final.session -cne $ready.session -or $final.old_state_usable -ne $false -or $final.total_errors -ne 0) {
    throw "Reload sleep status mismatch: $($run.DebugFiles['sleep_ready.json']) / $($run.DebugFiles['reload_status.json'])"
}
$expected = @(
    'old picture verified letterbox/nearest'
    'old SDL=640x0 after present'
    'old sleep Ext/Main continues; render delta=0; reload queued'
    'old ready SDL=640x0; render delta=0; killed victim'
    'old sleep del recycled; queued 160x60 stretch/linear pause'
    'new init inherited 160x60 stretch/linear; SDL=640x0'
    'new sleep Ext 1 SDL=640x0 render=0'
    'new sleep Pause 1 render=0'
    'new sleep Ext 2 SDL=640x0 render=0'
    'new sleep Pause 2 render=0'
    'new sleep Ext 3 SDL=640x0 render=0'
    'new sleep Pause 3 render=0'
    'new sleep Ext 4 SDL=640x0 render=0'
    'restored SDL=640x480 inside Ext; current frame remains asleep'
    'new sleep Pause 4 render=0'
    'first active Ext paused; frame=160x60 stretch/linear'
    'first active Pause rendered and capture requested'
    'PASS first active Pause snapshot red/yellow linear; next Ext read pixels'
    'new exit complete'
)
$observed = @($run.Lines -cmatch '^\[L1\]\[[^]]+\]\[script\] reload-sleep ' -creplace '^.*?reload-sleep ', '')
if (($observed -join "`n") -cne ($expected -join "`n")) {
    throw "Reload sleep receipts mismatch:`n$($run.Lines -join "`n")"
}
Write-Host "PASS reload-sleep (LuaWAG $($run.Version), exit=$($run.ExitCode))"
$run.Lines -cmatch $timingPattern | ForEach-Object { Write-Host "  Timing observation (no latency assertion): $_" }
$observed | ForEach-Object { Write-Host "  $_" }
