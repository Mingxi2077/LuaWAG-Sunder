param(
    [Parameter(Mandatory = $true)]
    [string]$PackageDir,
    [ValidateSet('del-main', 'del-pause')]
    [string[]]$Cases = @('del-main', 'del-pause')
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'invoke-release-test.ps1')

function Test-ReloadCollisionGeneration([string]$Scenario) {
    $run = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture 'reload_collision_generation.lua' -OmitLumi `
        -Assets @{
            'collision_case.txt' = [Text.Encoding]::ASCII.GetBytes($Scenario)
            'generation.txt' = [Text.Encoding]::ASCII.GetBytes('old')
        } -ControlSnapshots @('collision_ready.json', 'collision_frame.json', 'collision_result.json', 'reload_status.json')

    $diagnostics = @($run.Lines -cmatch '^\[L[234]\]')
    if ($diagnostics.Count -gt 0) { throw "Unexpected diagnostics:`n$($diagnostics -join "`n")" }
    foreach ($name in @('collision_ready.json', 'collision_frame.json', 'collision_result.json', 'reload_status.json')) {
        if (-not $run.DebugFiles[$name]) { throw "Missing execution receipt: $name" }
    }
    $ready = $run.DebugFiles['collision_ready.json'] | ConvertFrom-Json
    $frame = $run.DebugFiles['collision_frame.json'] | ConvertFrom-Json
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
        throw 'Expected ready -> committed, with the new generation observing committed on its first Ext.'
    }
    $result = $run.DebugFiles['collision_result.json'] | ConvertFrom-Json
    $pause = if ($Scenario -ceq 'del-pause') { 1 } else { 0 }
    if ($result.case -cne $Scenario -or $result.generation -cne 'new' -or
        $result.main -ne 1 -or $result.pause -ne $pause -or $result.forward -ne 1 -or
        $result.reverse -ne 1 -or $result.dropped -ne 0 -or $result.del -ne 1) {
        throw "Wrong callback receipts: $($result | ConvertTo-Json -Compress)"
    }

    $observed = @(foreach ($line in $run.Lines) {
        if ($line -cmatch '^\[L1\]\[[^]]+\]\[script\] reload-collision (.*)$') { $Matches[1] }
    })
    $mode = if ($pause) { 'paused' } else { 'normal' }
    $expected = @(
        "old init $Scenario", 'old queued reload', 'old ready; killed victim',
        'old del queued pair after recycle', "new init $Scenario", "new first Ext $mode"
    )
    if ($pause) { $expected += 'new Pause queued discard; resume requested' }
    $expected += @('new Main registered both directions', 'new forward callback usable',
        'new reverse callback usable', 'new dispatcher usable', "PASS $Scenario", 'new exit complete')
    # Callback order is not a contract. Each receipt must occur exactly once;
    # phase, generation, handle direction and completion are asserted in Lua.
    if ((($observed | Sort-Object) -join "`n") -cne (($expected | Sort-Object) -join "`n")) {
        throw "Collision receipts differ.`nExpected: $($expected -join ' -> ')`nObserved: $($observed -join ' -> ')"
    }
    Write-Host "PASS reload-collision-generation $Scenario (LuaWAG $($run.Version), engine exit=$($run.ExitCode))"
    Write-Host "  $($observed -join ' -> ')"
}

$failed = @()
foreach ($scenario in $Cases) {
    try { Test-ReloadCollisionGeneration $scenario }
    catch {
        Write-Host "FAIL reload-collision-generation ${scenario}: $($_.Exception.Message)"
        $failed += $scenario
    }
}
if ($failed.Count -gt 0) { throw "Reload collision generation cases did not pass: $($failed -join ', ')." }
