param(
    [Parameter(Mandatory = $true)]
    [string]$PackageDir
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "invoke-release-test.ps1")
$run = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture "rng_contract.lua"
$events = @(foreach ($line in $run.Lines) {
    if ($line -cmatch '^\[L1\]\[[^]]+\]\[script\] (rng-contract .+)$') { $Matches[1] }
})
$summary = @($events | Where-Object { $_ -cmatch '^rng-contract result checks=200 failures=0$' })
if ($summary.Count -ne 1 -or ($events -cmatch '^rng-contract FAIL ')) {
    $tail = ($run.Lines | Select-Object -Last 10) -join "`n"
    throw "RNG contract failed (LuaWAG $($run.Version), exit=$($run.ExitCode)).`n$($events -join "`n")`nLog tail:`n$tail"
}
Write-Host "PASS rng-contract Lua (LuaWAG $($run.Version), exit=$($run.ExitCode))"
Write-Host "  $($summary[0])"
