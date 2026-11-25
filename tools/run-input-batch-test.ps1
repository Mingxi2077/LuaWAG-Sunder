param(
    [Parameter(Mandatory = $true)]
    [string]$PackageDir,
    [Parameter(Mandatory = $true)]
    [string]$InjectorDll
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "invoke-release-test.ps1")
$dll = [IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $InjectorDll).ProviderPath)
foreach ($mode in 'letterbox', 'stretch') {
    $run = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture 'input_batch.lua' -Assets @{
        'input_batch_inject.dll' = $dll
        'input-case.txt' = [Text.Encoding]::ASCII.GetBytes($mode)
    }
    $errors = @($run.Lines -cmatch '^\[L2\]\[[^]]+\]\[error\]')
    $receipts = @(foreach ($line in $run.Lines) {
        if ($line -cmatch '^\[L1\]\[[^]]+\]\[script\] input-batch (.+)$') { $Matches[1] }
    })
    $coords = if ($mode -eq 'stretch') { 'down=(-32,60) move=(16,52) up=(48,20)' }
        else { 'down=(-32,76) move=(16,60) up=(48,-4)' }
    $transition = if ($mode -eq 'stretch') { 'stretch->letterbox old-y=52 next-empty-y=60' }
        else { 'letterbox->stretch old-y=60 next-empty-y=52' }
    $expected = @(
        'event round=4', 'ext round=4', 'ext round=5', "Event request $transition", 'event round=6', 'ext round=6'
        "$mode scene=320x120 output=640x480 $coords"
        'PASS ordered edges, coordinates, empty batch, isolated snapshots, query source'
    )
    if ($errors.Count -gt 0 -or ($receipts -join "`n") -cne ($expected -join "`n")) {
        $tail = ($run.Lines | Select-Object -Last 15) -join "`n"
        throw "Input-batch $mode mismatch (LuaWAG $($run.Version)).`nExpected:`n$($expected -join "`n")`nObserved:`n$($receipts -join "`n")`n$($errors -join "`n")`n$tail"
    }
    Write-Host "PASS input-batch $mode (LuaWAG $($run.Version), exit=$($run.ExitCode))"
    $receipts | ForEach-Object { Write-Host "  $_" }
}
