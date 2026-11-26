param(
    [Parameter(Mandatory = $true)][string]$PackageDir,
    [Parameter(Mandatory = $true)][string]$ProbeExe,
    [switch]$CaseSensitive
)
$ErrorActionPreference = 'Stop'
$package = (Resolve-Path -LiteralPath $PackageDir).ProviderPath
$probe = (Resolve-Path -LiteralPath $ProbeExe).ProviderPath
$root = Join-Path ([IO.Path]::GetTempPath()) ('luawag-gc-' + [guid]::NewGuid().ToString('N'))
$leaf = Join-Path $root 'Luminosa/WagLib'
$savedPath = $env:PATH
try {
    if ($CaseSensitive) {
        $base = Join-Path $root 'Luminosa'
        [void][IO.Directory]::CreateDirectory($base)
        fsutil file setCaseSensitiveInfo $base enable
        if ($LASTEXITCODE -ne 0) { throw 'Could not enable fixture directory case sensitivity' }
    }
    [void][IO.Directory]::CreateDirectory($leaf)
    if ($CaseSensitive) {
        fsutil file setCaseSensitiveInfo $leaf enable
        if ($LASTEXITCODE -ne 0) { throw 'Could not enable bootstrap directory case sensitivity' }
    }
    $env:PATH = "$package;$savedPath"
    & $probe $root
    if ($LASTEXITCODE -ne 0) { throw "Preflight GC test failed (exit=$LASTEXITCODE)" }
    if ($CaseSensitive) {
        [IO.File]::WriteAllText((Join-Path $leaf 'init.lua'), 'return true')
        & $probe $root accepted
        if ($LASTEXITCODE -ne 0) { throw 'Exact bootstrap rejected in sensitive root' }
        Rename-Item -LiteralPath $leaf -NewName 'waglib'
        try {
            & $probe $root rejected
            if ($LASTEXITCODE -ne 0) { throw 'Mismatched directory accepted in sensitive root' }
        } finally { Rename-Item -LiteralPath (Join-Path $base 'waglib') -NewName 'WagLib' }
        Rename-Item -LiteralPath (Join-Path $leaf 'init.lua') -NewName 'INIT.LUA'
        try {
            & $probe $root rejected
            if ($LASTEXITCODE -ne 0) { throw 'Mismatched file accepted in sensitive directory' }
        } finally { Rename-Item -LiteralPath (Join-Path $leaf 'INIT.LUA') -NewName 'init.lua' }
        & $probe $root accepted
        if ($LASTEXITCODE -ne 0) { throw 'Exact bootstrap rejected in sensitive directory' }
    }
} finally {
    $env:PATH = $savedPath
    [IO.File]::Delete((Join-Path $leaf 'init.lua'))
    [IO.Directory]::Delete($leaf)
    [IO.Directory]::Delete((Join-Path $root 'Luminosa'))
    [IO.Directory]::Delete($root)
}
