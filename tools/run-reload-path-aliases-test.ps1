param(
    [Parameter(Mandatory = $true)][string]$PackageDir,
    [ValidateSet('directory','directory-dot','directory-double-dot','stream','stream-lower',
        'stream-colon','stream-dot','stream-space','named-stream','stream-missing',
        'extended','extended-stream','extended-file-dot','extended-directory-dot',
        'extended-stream-tail-dot','extended-forward-slash','extended-double-separator',
        'extended-trailing-separator','normal-trailing-separator')]
    [string[]]$Cases = @('directory','directory-dot','directory-double-dot','stream','stream-lower',
        'stream-colon','stream-dot','stream-space','named-stream','stream-missing',
        'extended','extended-stream','extended-file-dot','extended-directory-dot',
        'extended-stream-tail-dot','extended-forward-slash','extended-double-separator',
        'extended-trailing-separator','normal-trailing-separator')
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'invoke-release-test.ps1')
foreach ($case in $Cases) {
    $assets = @{'case.txt'=$case; 'generation.txt'='old'; '../Theme/probe.lua'='return "ready"'; '../../external/probe.lua'='return "external"'}
    if ($case -ceq 'stream-missing') { $assets['../Theme/phase3_alias_added.lua'] = '' }
    foreach ($name in @($assets.Keys)) { $assets[$name] = [Text.Encoding]::ASCII.GetBytes($assets[$name]) }
    $extended = $case.StartsWith('extended', [StringComparison]::Ordinal)
    $run = Invoke-ReleaseTest -PackageDir $PackageDir -Fixture 'reload_path_aliases.lua' -Assets $assets `
        -ControlSnapshots @('path_alias_ready.json','reload_status.json') -ExplicitRoot:$extended
    $ready = $run.DebugFiles['path_alias_ready.json'] | ConvertFrom-Json
    $status = $run.DebugFiles['reload_status.json'] | ConvertFrom-Json
    $cold, $hot = switch ($case) {
        { $_ -cin @('directory','directory-double-dot','stream-colon','stream-dot',
            'extended-file-dot','extended-directory-dot','extended-stream-tail-dot','extended-forward-slash',
            'extended-double-separator','extended-trailing-separator','normal-trailing-separator') } { 'external'; 'external' }
        'named-stream' { 'named-ready'; 'named-disk' }
        'stream-missing' { 'missing'; 'missing' }
        default { 'ready'; 'ready' }
    }
    $observed = @($run.Lines -cmatch '^\[L1\]\[[^]]+\]\[script\] path-alias ' -creplace '^.*?path-alias ', '')
    $expected = @("$case old $cold", "$case new $hot")
    if ($ready.scope -cne 'scripts' -or $ready.phase -cne 'ready' -or $ready.reload_id -ne 1 -or
        $ready.old_state_usable -ne $true -or $ready.total_errors -ne 0 -or $ready.truncated -ne $false -or
        @($ready.errors).Count -ne 0 -or $status.scope -cne 'scripts' -or $status.phase -cne 'committed' -or
        $status.reload_id -ne $ready.reload_id -or $status.session -cne $ready.session -or
        $status.old_state_usable -ne $false -or $status.total_errors -ne 0 -or $status.truncated -ne $false -or
        @($status.errors).Count -ne 0 -or ($observed -join "`n") -cne ($expected -join "`n") -or
        @($run.Lines -cmatch '^\[L[234]\]').Count) {
        throw "Path alias $case changed cold/hot resolution: $($run.Lines -join [Environment]::NewLine)"
    }
    Write-Host "PASS path-alias ${case}: cold=$cold hot=$hot"
}
