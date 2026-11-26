param([Parameter(Mandatory = $true)][string]$PackageDir)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'invoke-release-test.ps1')
foreach ($case in @('pause','resume')) {
    $run = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture 'reload_init_pause.lua' -Assets @{
        'case.txt' = [Text.Encoding]::ASCII.GetBytes($case)
        'generation.txt' = [Text.Encoding]::ASCII.GetBytes('old')
    } -ControlSnapshots @('reload_status.json')
    $status = $run.DebugFiles['reload_status.json'] | ConvertFrom-Json
    $mode = if ($case -ceq 'pause') { 'paused' } else { 'normal' }
    $observed = @($run.Lines -cmatch '\[script\] reload-init-pause ' -creplace '^.*reload-init-pause ', '')
    $expected = @("new requested $mode", "new $mode logic=2 render=2")
    if ($status.phase -cne 'committed' -or $status.reload_id -ne 1 -or $status.total_errors -ne 0 -or
        ($observed -join '|') -cne ($expected -join '|') -or @($run.Lines -cmatch '^\[L[234]\]').Count) {
        throw "Init $case did not survive reload: $($run.Lines -join [Environment]::NewLine)"
    }
    Write-Host "PASS reload-init-$case (two matching logic/render rounds)"
}
