param(
    [Parameter(Mandatory = $true)]
    [string]$PackageDir
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "invoke-release-test.ps1")
$run = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture "container_batch.lua" -Assets @{
    "sprite.bmp" = [Convert]::FromBase64String("Qk0+AAAAAAAAADYAAAAoAAAAAgAAAAEAAAABABgAAAAAAAgAAAAAAAAAAAAAAAAAAAAAAAAAAAD/AP8AAAA=")
}
$errors = @($run.Lines -cmatch '^\[L2\]\[[^]]+\]\[error\]')
$receipts = @(foreach ($line in $run.Lines) {
    if ($line -cmatch '^\[L1\]\[[^]]+\]\[script\] container-batch (.*)$') { $Matches[1] }
})
$expected = @(
    'nan-position', 'infinite-speed', 'float-overflow', 'nonnumeric-position', 'fractional-color',
    'color-overflow', 'fractional-frame', 'frame-overflow', 'fractional-blend', 'motion-overflow',
    'visible-overflow', 'fractional-layer', 'nan-layer', 'positive-infinite-layer', 'negative-infinite-layer',
    'layer-outside-exact-range', 'layer-below-exact-range', 'fractional-vcolor',
    'fractional-tex-alpha', 'stale-handle', 'first-invalid-field', 'raw-hole', 'count-and-pool',
    'valid', 'handle-routed', 'duplicate-and-stack', 'numeric-strings',
    'weak-type-error', 'weak-range-error', 'block-failure-atomic', 'block-error-order', 'block-input-isolation',
    'large-extras-atomic', 'large-extras-return', 'frame-at-collect'
) | ForEach-Object { "$_ PASS" }
if ($errors.Count -gt 0 -or ($receipts -join "`n") -cne ($expected -join "`n")) {
    throw "Container-batch regression (LuaWAG $($run.Version)):`n$(($errors + $receipts) -join "`n")"
}
Write-Host "PASS container-batch $($receipts.Count)/$($expected.Count) (LuaWAG $($run.Version), engine exit=$($run.ExitCode))"
$receipts | Select-Object -Last 4 | ForEach-Object { Write-Host "  $_" }
