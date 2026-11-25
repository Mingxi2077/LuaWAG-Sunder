param(
    [Parameter(Mandatory = $true)]
    [string]$PackageDir,
    [Parameter(Mandatory = $true)]
    [string]$ProbeExe,

    [string[]]$Cases = @("wait-until-return", "scan-while-held", "send-room", "send-full",
                         "send-handoff", "recv-room", "recv-full", "pending-after-stop",
                         "pending-full", "se-preempt", "shutdown-holders", "thread-handoff")
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "test-audio-wav.ps1")
$package = (Resolve-Path -LiteralPath $PackageDir).ProviderPath
$probe = (Resolve-Path -LiteralPath $ProbeExe).ProviderPath
$path = $env:PATH
$dir = (New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) (
    "luawag-pcm-" + [guid]::NewGuid().ToString("N")))).FullName
$a = Join-Path $dir "a.wav"
$b = Join-Path $dir "b.wav"

$failed = @()
try {
    [IO.File]::WriteAllBytes($a, (New-TestWav 4096 8192))
    [IO.File]::WriteAllBytes($b, (New-TestWav 4096 16384))
    $env:PATH = "$package;$path"
    foreach ($case in $Cases) {
        & $probe $case $a $b
        if ($LASTEXITCODE -ne 0) { $failed += "$case (exit=$LASTEXITCODE)" }
    }
} finally {
    $env:PATH = $path
    [IO.File]::Delete($a)
    [IO.File]::Delete($b)
    [IO.Directory]::Delete($dir)
}
if ($failed.Count -gt 0) { throw "PCM reclaim cases did not pass: $($failed -join ', ')." }
