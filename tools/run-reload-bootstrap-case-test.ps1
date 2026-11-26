param([Parameter(Mandatory = $true)][string]$PackageDir)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'invoke-release-test.ps1')
$run = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture 'reload_bootstrap_case.lua' `
    -Assets @{'generation.txt' = [Text.Encoding]::ASCII.GetBytes('old')} `
    -ControlSnapshots @('reload_status.json')
$status = $run.DebugFiles['reload_status.json'] | ConvertFrom-Json
if ($status.phase -cne 'committed' -or $status.reload_id -ne 1 -or $status.total_errors -ne 0 -or
    @($run.Lines -cmatch 'bootstrap-case new generation initialized$').Count -ne 1 -or
    @($run.Lines -cmatch 'bootstrap-case new frame$').Count -ne 1 -or
    @($run.Lines -cmatch '^\[L[234]\]').Count) {
    throw "Bootstrap spelling must survive reload: $($run.DebugFiles['reload_status.json'])"
}
Write-Host 'PASS reload-bootstrap-case (waglib/INIT.LUA, new initialization and frame)'
