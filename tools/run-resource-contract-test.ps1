param([Parameter(Mandatory = $true)][string]$PackageDir)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'invoke-release-test.ps1')
$run = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture 'resource_contract.lua' -Assets @{
    'ok.bmp' = [Convert]::FromBase64String('Qk0+AAAAAAAAADYAAAAoAAAAAgAAAAEAAAABABgAAAAAAAgAAAAAAAAAAAAAAAAAAAAAAAAAAAD/AP8AAAA=')
    'broken.bmp' = [Text.Encoding]::ASCII.GetBytes('not a BMP')
    'ok.glsl' = [Text.Encoding]::ASCII.GetBytes("#version 330 core`nout vec4 c; void main(){c=vec4(1.0);}")
    'test.ttf' = [IO.File]::ReadAllBytes((Join-Path $env:WINDIR 'Fonts/segoeui.ttf'))
}
$events = @(foreach ($line in $run.Lines) {
    if ($line -cmatch '^\[L1\]\[[^]]+\]\[script\] resource-contract (.+)$') { $Matches[1] }
})
$expected = @('image decode failure kept name and 2x1 handle',
    'font read failure kept native face and wrapper binding',
    'shader read failure invalidated old handle; new handle usable')
$errors = @($run.Lines -cmatch '^\[L2\]\[[^]]+\]\[error\]')
if ($errors.Count -or ($events -join "`n") -cne ($expected -join "`n")) {
    throw "Resource contract failed (LuaWAG $($run.Version)):`n$($events + $errors -join "`n")"
}
Write-Host "PASS resource-contract (LuaWAG $($run.Version)): $($events -join '; ')"
