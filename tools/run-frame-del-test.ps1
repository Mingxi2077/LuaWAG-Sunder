param(
    [Parameter(Mandatory = $true)]
    [string]$PackageDir
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "invoke-release-test.ps1")
$run = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture "frame_del.lua"

$events = @(foreach ($line in $run.Lines) {
    if ($line -cmatch '^\[L1\]\[[^]]+\]\[script\] frame-del (.+)$') { $Matches[1] }
})
if ($events.Count -eq 0 -or $events[0] -cnotmatch '^before frame=([1-9][0-9]*) ') {
    $tail = ($run.Lines | Select-Object -Last 15) -join "`n"
    throw "Missing initial frame-del sample.`n$tail"
}
$frame = [long]$Matches[1]
$expected = @(
    "before frame=$frame alive=true live=1 occupied=1 calls=0"
    "kill frame=$frame alive=false live=0 occupied=1 calls=0"
    "render_end frame=$frame alive=false live=0 occupied=1 calls=0"
    "del same=true alive=false live=0 occupied=0 calls=1"
    "queued followup alive=false live=0 occupied=1 calls=1"
    "next frame=$($frame + 1) alive=false live=0 occupied=1 calls=1"
    "followup render_end frame=$($frame + 1) alive=false live=0 occupied=1 calls=1"
    "followup del same=true alive=false live=0 occupied=0 calls=2"
    "finish frame=$($frame + 2) alive=false live=0 occupied=0 calls=2"
)
$errors = @($run.Lines -cmatch '^\[L2\]\[[^]]+\]\[error\]')
if ($errors.Count -gt 0 -or ($events -join "`n") -cne ($expected -join "`n")) {
    throw "Unexpected frame-del samples (LuaWAG $($run.Version), exit=$($run.ExitCode)).`nExpected:`n$($expected -join "`n")`nObserved:`n$($events -join "`n")"
}
Write-Host "PASS frame-del (LuaWAG $($run.Version), exit=$($run.ExitCode))"
$events | ForEach-Object { Write-Host "  $_" }
