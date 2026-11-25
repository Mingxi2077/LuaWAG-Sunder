param(
    [Parameter(Mandatory = $true)]
    [string]$PackageDir,
    [Parameter(Mandatory = $true)]
    [string]$InjectorDll
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "invoke-release-test.ps1")
$injector = (Resolve-Path -LiteralPath $InjectorDll).ProviderPath
$run = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture "focus_input.lua" -Assets @{
    "focus_input_inject.dll" = [IO.File]::ReadAllBytes($injector)
}

$scriptErrors = @($run.Lines -cmatch '^\[L2\]\[[^]]+\]\[error\]')
if ($scriptErrors.Count -gt 0) {
    throw "Focus-input fixture reported errors:`n$($scriptErrors -join "`n")"
}
$events = @(foreach ($line in $run.Lines) {
    if ($line -cmatch '^\[L1\]\[[^]]+\]\[script\] focus-input (.+)$') { $Matches[1] }
})
$expected = @(
    "on_event round=4 batch=table[Z,wheel:101]"
    "ext round=4 batch=table[Z,wheel:101]"
    "lose round=5 batch=nil"
    "on_event round=5 batch=table[X,wheel:102]"
    "ext round=5 batch=table[X,wheel:102]"
    "gain round=6 batch=nil"
    "on_event round=6 batch=table[C,wheel:103]"
    "ext round=6 batch=table[C,wheel:103]"
)
if (($events -join "`n") -cne ($expected -join "`n")) {
    $reason = if ((($events -creplace ' batch=.*$') -join "`n") -cne (($expected -creplace ' batch=.*$') -join "`n")) {
        "Missing, extra, or out-of-order hook receipts."
    } elseif ((($events -cmatch '^(on_event|ext) ') -join "`n") -cne (($expected -cmatch '^(on_event|ext) ') -join "`n")) {
        "Incorrect probe batch after input sampling."
    } else {
        "Focus hooks must see nil before input sampling."
    }
    $tail = ($run.Lines | Select-Object -Last 15) -join "`n"
    throw "Focus-input regression (LuaWAG $($run.Version), engine exit=$($run.ExitCode)): $reason`nExpected:`n$($expected -join "`n")`nObserved:`n$($events -join "`n")`nLog tail:`n$tail"
}
Write-Host "PASS focus-input (LuaWAG $($run.Version), engine exit=$($run.ExitCode))"
$events | ForEach-Object { Write-Host "  $_" }

$automatic = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture "focus_pause.lua" -EnableFocusPause -Assets @{
    "focus_input_inject.dll" = [IO.File]::ReadAllBytes($injector)
}
$scriptErrors = @($automatic.Lines -cmatch '^\[L2\]\[[^]]+\]\[error\]')
$events = @(foreach ($line in $automatic.Lines) {
    if ($line -cmatch '^\[L1\]\[[^]]+\]\[script\] focus-pause (.+)$') { $Matches[1] }
})
$expected = @("round=4 Main", "round=5 Main", "round=6 Pause", "round=7 Pause",
    "round=8 Pause", "round=9 Pause", "round=10 Main")
if ($scriptErrors.Count -gt 0 -or ($events -join "`n") -cne ($expected -join "`n")) {
    throw "Focus-pause receipts mismatch.`n$(($scriptErrors + $events) -join "`n")"
}
Write-Host "PASS focus-pause (LuaWAG $($automatic.Version), engine exit=$($automatic.ExitCode))"
$events | ForEach-Object { Write-Host "  $_" }
