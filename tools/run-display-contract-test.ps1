param(
    [Parameter(Mandatory = $true)] [string]$PackageDir,
    [Parameter(Mandatory = $true)] [string]$InjectorDll,
    [switch]$Borderless
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'invoke-release-test.ps1')
$dll = [IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $InjectorDll).ProviderPath)
$expected = @{
    windowed = @(
        'choose=true; primitives=0 results; new viewport, old applied'
        'del old applied; fresh letterbox black/white/green/black'
        'next scene=160x60 stretch/linear; requested=640.25x480.25 actual=640x480'
        'fresh stretch red/yellow; same-hook live=632x464 frozen=160x60'
        'PASS windowed: duplicate request did not reassert window'
    )
    borderless = @(
        'del paused; fullscreen cache and SDL still windowed'
        'entered desktop borderless; fullscreen-only pause froze frame'
        'restored original SDL rect and flags'
        'PASS borderless: user pause retained; windowed override restored at saved position'
    )
}
$cases = @('windowed')
if ($Borderless) { $cases += 'borderless' }
foreach ($case in $cases) {
    $run = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture 'display_contract.lua' -Assets @{
        'input_batch_inject.dll' = $dll
        'display-case.txt' = [Text.Encoding]::ASCII.GetBytes($case)
    }
    $errors = @($run.Lines -cmatch '^\[L2\]\[[^]]+\]\[error\]')
    $receipts = @(foreach ($line in $run.Lines) {
        if ($line -cmatch '^\[L1\]\[[^]]+\]\[script\] display-contract (.+)$') { $Matches[1] }
    })
    if ($errors.Count -or ($receipts -join "`n") -cne ($expected[$case] -join "`n")) {
        $tail = ($run.Lines | Select-Object -Last 20) -join "`n"
        throw "Display-contract $case (LuaWAG $($run.Version)).`nExpected:`n$($expected[$case] -join "`n")`nObserved:`n$($receipts -join "`n")`n$($errors -join "`n")`n$tail"
    }
    Write-Host "PASS display-contract $case (LuaWAG $($run.Version), exit=$($run.ExitCode))"
    $run.Lines -cmatch '^\[L1\]\[[^]]+\]\[script\] display-geometry ' | ForEach-Object { Write-Host "  $_" }
    $receipts | ForEach-Object { Write-Host "  $_" }
}
