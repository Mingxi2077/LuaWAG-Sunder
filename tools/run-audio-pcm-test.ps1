param(
    [Parameter(Mandatory = $true)]
    [string]$PackageDir
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "invoke-release-test.ps1")
. (Join-Path $PSScriptRoot "test-audio-wav.ps1")

$wavA = New-TestWav 4096 8192
$wavB = New-TestWav 4096 16384
$binding = "binding old=stale new=valid"
$expected = [ordered]@{
    "control" = @("queued", "baseline A", "after-gain A", "done")
    "pending-rebind" = @("queued", $binding, "stale-play rejected", "baseline A", "after-gain A", "done")
    "pending-reload" = @("queued", "detached", "detached-play rejected", $binding,
        "stale-play rejected", "baseline A", "after-gain A", "done")
    "failed-rebind" = @("queued", "failed-load rejected", "binding old=valid", "baseline A", "after-gain A", "done")
    "active-rebind" = @("queued", "baseline A", $binding, "stale-play rejected", "after-gain A", "done")
}

$failed = @()
$audioDriver = $env:SDL_AUDIO_DRIVER
try {
    $env:SDL_AUDIO_DRIVER = "dummy"
    foreach ($case in $expected.Keys) {
        try {
            $run = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture "audio_pcm.lua" -Assets @{
                "pcm-a.wav" = $wavA
                "pcm-b.wav" = $wavB
                "pcm-broken.wav" = [Text.Encoding]::ASCII.GetBytes("invalid wav")
                "audio-pcm-case.txt" = [Text.Encoding]::ASCII.GetBytes($case)
            }
            $scriptErrors = @($run.Lines -cmatch '^\[L2\]\[[^]]+\]\[error\]')
            if ($scriptErrors.Count -gt 0) { throw ($scriptErrors -join "`n") }
        } catch {
            Write-Host "INVALID audio-pcm ${case}: $($_.Exception.Message)"
            $failed += $case
            if ($case -ceq "control") { break }
            continue
        }
        $events = @(foreach ($line in $run.Lines) {
            if ($line -cmatch '^\[L1\]\[[^]]+\]\[script\] audio-pcm (.+)$') { $Matches[1] }
        })
        Write-Host "audio-pcm $case (LuaWAG $($run.Version), engine exit=$($run.ExitCode)): $($events -join ' -> ')"
        $observed = $events -creplace ' wave=.*$'
        if (($observed -join "`n") -cne ($expected[$case] -join "`n")) {
            $status = if ($case -ceq "control") { "INVALID" } else { "FAIL" }
            Write-Host "$status audio-pcm ${case}: expected $($expected[$case] -join ' -> ')"
            $failed += $case
            if ($case -ceq "control") { break }
        } else {
            Write-Host "PASS audio-pcm $case"
        }
    }
} finally {
    $env:SDL_AUDIO_DRIVER = $audioDriver
}
if ($failed.Count -gt 0) { throw "PCM generation cases did not pass: $($failed -join ', ')." }
