param(
    [Parameter(Mandatory = $true)]
    [string]$PackageDir
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "invoke-release-test.ps1")
. (Join-Path $PSScriptRoot "test-audio-wav.ps1")

$run = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture "audio_ownership.lua" -Assets @{
    "ownership-a.wav" = (New-TestWav 256)
    "ownership-b.wav" = (New-TestWav 512)
}
$scriptErrors = @($run.Lines -cmatch '^\[L2\]\[[^]]+\]\[error\]')
if ($scriptErrors.Count -gt 0) {
    throw "Audio-ownership fixture reported errors:`n$($scriptErrors -join "`n")"
}
$events = @(foreach ($line in $run.Lines) {
    if ($line -cmatch '^\[L1\]\[[^]]+\]\[script\] audio-ownership (.+)$') { $Matches[1] }
})
$expected = @("pending-visible-before-mixer", "detached-and-reloaded", "old-mixer-voice-survived", "stop-received")
if (($events -join "`n") -cne ($expected -join "`n")) {
    throw "Unexpected audio-ownership events (LuaWAG $($run.Version)): $($events -join ', ')"
}
Write-Host "PASS audio-ownership (LuaWAG $($run.Version), exit=$($run.ExitCode)): $($events -join ', ')"
