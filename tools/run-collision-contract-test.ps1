param(
    [Parameter(Mandatory = $true)]
    [string]$PackageDir
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "invoke-release-test.ps1")
$run = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture "collision_contract.lua"
$events = @(foreach ($line in $run.Lines) {
    if ($line -cmatch '^\[L1\]\[[^]]+\]\[script\] collision-contract (.+)$') { $Matches[1] }
})
$expected = @(foreach ($case in @("square", "ellipse", "ellipse-tangent")) {
    foreach ($query in @("pair", "reverse", "one", "one-reverse")) {
        "$case-$query pairs=1 ordered=true"
    }
})
$expected += @(
    "disabled-with-hit-rejected ok=true"
    "enabled-without-hit-rejected ok=true"
    "old-handles-invalid ok=true"
    "first-logic-end ok=true"
    "logic-read pairs=1 ordered=true"
    "stale-kill-empty ok=true"
    "stale-replace-empty ok=true"
    "impl-move-cached-pair ok=true"
    "impl-move-one pairs=1 ordered=true"
    "impl-shape-cached-pair pairs=1 ordered=true"
    "impl-shape-current-source ok=true"
    "impl-shape-cached-target pairs=1 ordered=true"
    "replacement-live pairs=1 ordered=true"
    "first-render-begin ok=true"
    "pause-registered ok=true"
    "paused-logic ok=true"
    "paused-render-begin ok=true"
    "old-kill-registration-rejected ok=true"
    "old-replace-registration-rejected ok=true"
    "saved-handles ok=true"
    "resume-logic-end ok=true"
    "after-kill-empty ok=true"
    "resumed-live pairs=1 ordered=true"
    "resumed-render-begin ok=true"
    "summary callbacks=23 failures=0"
)

$expectedSorted = ($expected | Sort-Object -CaseSensitive) -join "`n"
$eventsSorted = ($events | Sort-Object -CaseSensitive) -join "`n"
$errors = @($run.Lines -cmatch '^\[L2\]\[[^]]+\]\[error\]')
if ($errors.Count -gt 0 -or $eventsSorted -cne $expectedSorted) {
    throw "Unexpected collision-contract results (LuaWAG $($run.Version), exit=$($run.ExitCode)).
Expected:
$($expected -join "`n")
Observed:
$($events -join "`n")
L2 errors:
$($errors -join "`n")"
}
Write-Host "PASS collision-contract (LuaWAG $($run.Version), exit=$($run.ExitCode))"
$events | ForEach-Object { Write-Host "  $_" }
